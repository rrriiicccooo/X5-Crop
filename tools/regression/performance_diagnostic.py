"""Profile selected production sources as a non-gating development diagnostic."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from typing import Any, Sequence

from .environment_identity import verification_environment_identity
from .performance import require_frozen_performance_environment
from .performance_identity import cohort_sha256, load_performance_sources
from .performance_profile import (
    PROFILE_ARTIFACT_FILENAME,
    REPORT_ARTIFACT_FILENAME,
    profile_source,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DIAGNOSTIC_SCHEMA = "x5crop_performance_profile_diagnostic_v1"
DIAGNOSTIC_SCOPE = "production_cli_profile_diagnostic_not_performance_gate"
SUMMARY_FILENAME = "performance_profile_diagnostic.json"


def _git(*args: str) -> str:
    return subprocess.run(
        ("git", *args),
        cwd=PROJECT_ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout.rstrip("\n")


def _git_snapshot() -> tuple[str, list[str]]:
    head = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain", "--untracked-files=all")
    dirty_paths = [
        line[3:] if len(line) >= 3 else line
        for line in status.splitlines()
        if line
    ]
    return head, dirty_paths


def _prepare_output_root(output_root: Path) -> Path:
    candidate = Path(output_root).expanduser()
    if candidate.exists() or candidate.is_symlink():
        raise ValueError(
            f"performance profile diagnostic output root already exists: "
            f"{candidate}"
        )
    resolved = candidate.resolve()
    if resolved.exists() or resolved.is_symlink():
        raise ValueError(
            f"performance profile diagnostic output root already exists: "
            f"{resolved}"
        )
    return resolved


def _select_sources(sample_ids: Sequence[str], sources) -> tuple[Any, ...]:
    requested = tuple(str(sample_id) for sample_id in sample_ids)
    if not requested:
        raise ValueError("performance profile diagnostic requires a sample ID")
    duplicates = tuple(
        sample_id
        for index, sample_id in enumerate(requested)
        if sample_id in requested[:index]
    )
    if duplicates:
        names = ", ".join(dict.fromkeys(duplicates))
        raise ValueError(
            f"performance profile diagnostic sample IDs are duplicated: {names}"
        )
    by_id = {str(source.sample_id): source for source in sources}
    unknown = tuple(sample_id for sample_id in requested if sample_id not in by_id)
    if unknown:
        raise ValueError(
            "performance profile diagnostic sample ID is unknown: "
            + ", ".join(unknown)
        )
    return tuple(by_id[sample_id] for sample_id in requested)


def _retained_files(output_root: Path, source_id: str) -> list[str]:
    artifact_root = output_root / source_id
    paths = (
        artifact_root / PROFILE_ARTIFACT_FILENAME,
        artifact_root / REPORT_ARTIFACT_FILENAME,
    )
    return [path.relative_to(output_root).as_posix() for path in paths]


def run_performance_profile_diagnostic(
    sample_ids: Sequence[str],
    output_root: Path,
) -> dict[str, Any]:
    """Profile explicitly selected fixed-cohort sources and write a summary."""

    # This collision check deliberately precedes source loading and all sampling.
    root = _prepare_output_root(output_root)
    sources = load_performance_sources(verify_source_files=True)
    selected = _select_sources(sample_ids, sources)
    environment = verification_environment_identity()
    require_frozen_performance_environment(environment)
    head, dirty_paths = _git_snapshot()

    print(
        "performance profile diagnostic only "
        "(not a speed gate; no formal performance receipt)"
    )
    source_records: list[dict[str, Any]] = []
    for source in selected:
        profiled = profile_source(
            source,
            artifact_root=root / source.sample_id,
        )
        retained_files = _retained_files(root, source.sample_id)
        source_records.append(
            {
                "sample_id": source.sample_id,
                "source_sha256": source.source_sha256,
                "source_relative_path": source.source_relative_path,
                "format_id": source.format_id,
                "count": source.count,
                "profiled_source": profiled.as_record(),
                "retained_files": retained_files,
            }
        )
        print(
            f"diagnostic profile {source.sample_id}: "
            f"{profiled.wall_seconds:.3f}s"
        )

    summary = {
        "diagnostic_schema": DIAGNOSTIC_SCHEMA,
        "scope": DIAGNOSTIC_SCOPE,
        "participates_in_speed_gate": False,
        "head": head,
        "dirty_paths": dirty_paths,
        "environment": environment,
        "cohort_sha256": cohort_sha256(),
        "sources": source_records,
    }
    root.mkdir(parents=True, exist_ok=True)
    summary_path = root / SUMMARY_FILENAME
    with summary_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Profile selected production sources as a non-gating diagnostic",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--sample-id",
        dest="sample_ids",
        action="append",
        required=True,
        help="fixed performance-cohort sample ID; repeat for multiple sources",
    )
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args(argv)
    summary = run_performance_profile_diagnostic(
        args.sample_ids,
        args.output_root,
    )
    print(
        f"performance profile diagnostic summary: "
        f"{args.output_root.expanduser().resolve() / SUMMARY_FILENAME}"
    )
    print(
        "performance profile diagnostic only: "
        f"{len(summary['sources'])} source(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
