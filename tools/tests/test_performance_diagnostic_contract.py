from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from tools.regression import performance_diagnostic
from tools.regression.performance_diagnostic import (
    DIAGNOSTIC_SCOPE,
    SUMMARY_FILENAME,
    run_performance_profile_diagnostic,
)
from tools.regression.performance_profile import (
    PROFILE_ARTIFACT_FILENAME,
    REPORT_ARTIFACT_FILENAME,
    STAGE_NAMES,
    ProfiledSource,
    profile_source,
)


def _source(sample_id: str = "S094") -> SimpleNamespace:
    return SimpleNamespace(
        sample_id=sample_id,
        source_path=Path(f"/fixtures/{sample_id}.tif"),
        source_relative_path=f"Test/{sample_id}.tif",
        source_sha256="a" * 64,
        format_id="6x6",
        count=1,
        compression="none",
    )


def _profiled(sample_id: str = "S094") -> ProfiledSource:
    return ProfiledSource(
        sample_id=sample_id,
        wall_seconds=1.25,
        stages={name: 0.1 for name in STAGE_NAMES},
        process_peak_rss_bytes=123,
        runtime_peak_temporary_bytes=456,
    )


class PerformanceProfileDiagnosticContractTest(unittest.TestCase):
    def test_git_snapshot_preserves_unstaged_path_prefix(self) -> None:
        with mock.patch.object(
            performance_diagnostic.subprocess,
            "run",
            side_effect=(
                SimpleNamespace(stdout="c" * 40 + "\n"),
                SimpleNamespace(stdout=" M tools/changed.py\n?? tools/new.py\n"),
            ),
        ):
            head, dirty = performance_diagnostic._git_snapshot()
        self.assertEqual(head, "c" * 40)
        self.assertEqual(dirty, ["tools/changed.py", "tools/new.py"])

    def test_artifact_retention_is_optional_and_does_not_change_profile_shape(self) -> None:
        def fake_runner(command: list[str]):
            profile_path = Path(command[command.index("-o") + 1])
            profile_path.write_bytes(b"pstats")
            output = Path(command[command.index("--output") + 1])
            output.mkdir()
            (output / REPORT_ARTIFACT_FILENAME).write_text(
                '{"terminal": true}\n',
                encoding="utf-8",
            )
            return 1.25, 123, "", 0

        with tempfile.TemporaryDirectory() as temporary:
            artifact_root = Path(temporary) / "retained"
            with (
                mock.patch(
                    "tools.regression.performance_profile.run_with_peak_rss",
                    side_effect=fake_runner,
                ),
                mock.patch(
                    "tools.regression.performance_profile.validate_current_report_record"
                ),
                mock.patch(
                    "tools.regression.performance_profile._stage_times",
                    return_value={name: 0.1 for name in STAGE_NAMES},
                ),
                mock.patch(
                    "tools.regression.performance_profile._runtime_peak_temporary",
                    return_value=456,
                ),
            ):
                default = profile_source(_source())
                retained = profile_source(_source(), artifact_root=artifact_root)

            self.assertEqual(default, retained)
            self.assertEqual(
                (artifact_root / PROFILE_ARTIFACT_FILENAME).read_bytes(), b"pstats"
            )
            self.assertTrue(
                (artifact_root / REPORT_ARTIFACT_FILENAME).is_file()
            )
            self.assertEqual(
                (artifact_root / REPORT_ARTIFACT_FILENAME).read_text(
                    encoding="utf-8"
                ),
                '{"terminal": true}\n',
            )

    def test_existing_artifact_root_is_rejected_before_running_cli(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            artifact_root = Path(temporary) / "existing"
            artifact_root.mkdir()
            marker = artifact_root / "marker"
            marker.write_text("keep", encoding="utf-8")
            with mock.patch(
                "tools.regression.performance_profile.run_with_peak_rss"
            ) as runner:
                with self.assertRaisesRegex(ValueError, "already exists"):
                    profile_source(_source(), artifact_root=artifact_root)
            runner.assert_not_called()
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_output_root_collision_is_rejected_before_source_loading(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_root = Path(temporary) / "existing"
            output_root.mkdir()
            with (
                mock.patch.object(
                    performance_diagnostic, "load_performance_sources"
                ) as load_sources,
                mock.patch.object(
                    performance_diagnostic, "profile_source"
                ) as profile,
            ):
                with self.assertRaisesRegex(ValueError, "already exists"):
                    run_performance_profile_diagnostic(("S094",), output_root)
            load_sources.assert_not_called()
            profile.assert_not_called()

    def test_unknown_and_duplicate_sample_ids_are_rejected_before_sampling(self) -> None:
        source = _source()
        for requested in (("UNKNOWN",), ("S094", "S094")):
            with self.subTest(requested=requested), tempfile.TemporaryDirectory() as temporary:
                output_root = Path(temporary) / "diagnostic"
                with (
                    mock.patch.object(
                        performance_diagnostic,
                        "load_performance_sources",
                        return_value=(source,),
                    ),
                    mock.patch.object(
                        performance_diagnostic, "profile_source"
                    ) as profile,
                ):
                    with self.assertRaises(ValueError):
                        run_performance_profile_diagnostic(
                            requested,
                            output_root,
                        )
                profile.assert_not_called()
                self.assertFalse(output_root.exists())

    def test_summary_is_explicitly_non_gating_and_has_retained_paths(self) -> None:
        source = _source()

        def fake_profile(_source, *, artifact_root: Path):
            artifact_root.mkdir(parents=True)
            (artifact_root / PROFILE_ARTIFACT_FILENAME).write_bytes(b"pstats")
            (artifact_root / REPORT_ARTIFACT_FILENAME).write_text(
                '{"terminal": true}\n',
                encoding="utf-8",
            )
            return _profiled(_source.sample_id)

        with tempfile.TemporaryDirectory() as temporary:
            output_root = Path(temporary) / "diagnostic"
            with (
                mock.patch.object(
                    performance_diagnostic,
                    "load_performance_sources",
                    return_value=(source,),
                ),
                mock.patch.object(
                    performance_diagnostic,
                    "verification_environment_identity",
                    return_value={"threads": {"environment": {"OMP_NUM_THREADS": "1"}}},
                ),
                mock.patch.object(
                    performance_diagnostic,
                    "require_frozen_performance_environment",
                ),
                mock.patch.object(
                    performance_diagnostic,
                    "_git_snapshot",
                    return_value=("c" * 40, ["tools/new.py"]),
                ),
                mock.patch.object(
                    performance_diagnostic,
                    "cohort_sha256",
                    return_value="b" * 64,
                ),
                mock.patch.object(
                    performance_diagnostic,
                    "profile_source",
                    side_effect=fake_profile,
                ),
            ):
                summary = run_performance_profile_diagnostic(
                    ("S094",),
                    output_root,
                )

            self.assertEqual(summary["scope"], DIAGNOSTIC_SCOPE)
            self.assertIs(summary["participates_in_speed_gate"], False)
            self.assertEqual(summary["head"], "c" * 40)
            self.assertEqual(summary["dirty_paths"], ["tools/new.py"])
            record = summary["sources"][0]
            self.assertEqual(record["source_sha256"], "a" * 64)
            self.assertEqual(record["format_id"], "6x6")
            self.assertEqual(record["count"], 1)
            self.assertEqual(
                record["retained_files"],
                [
                    f"S094/{PROFILE_ARTIFACT_FILENAME}",
                    f"S094/{REPORT_ARTIFACT_FILENAME}",
                ],
            )
            serialized = json.dumps(summary)
            self.assertNotIn("receipt_schema", serialized)
            self.assertNotIn("mean_seconds_per_input", serialized)
            self.assertNotIn('"passed"', serialized)
            self.assertEqual(
                json.loads(
                    (output_root / SUMMARY_FILENAME).read_text(encoding="utf-8")
                ),
                summary,
            )


if __name__ == "__main__":
    unittest.main()
