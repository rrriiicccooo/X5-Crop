from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import tempfile
import unittest
from unittest import mock

from tools.regression.platform_check import check_platform_receipts
from tools.regression.platform_io import PLATFORM_IO_RESULT_SCHEMA, cohort_sha256, load_platform_sources
from tools.regression.platform_filesystems import FILESYSTEM_RESULT_SCHEMA
from tools.regression.performance import PERFORMANCE_RECEIPT_SCHEMA
from tools.regression.platform_receipt import (
    PLATFORM_RECEIPT_SCHEMA,
    TARGET_APPLE_SILICON,
    TARGET_INTEL_MAC,
    TARGET_WINDOWS_X64,
    _load_or_build_performance,
    _run_verifier,
    actual_target,
    validate_performance_host,
    validate_platform_receipt,
)


COMMIT = "1" * 40


def _receipt(target: str, performance_name: str, performance_sha: str) -> dict:
    system = "Windows" if target == TARGET_WINDOWS_X64 else "Darwin"
    machine = {
        TARGET_APPLE_SILICON: "arm64",
        TARGET_INTEL_MAC: "x86_64",
        TARGET_WINDOWS_X64: "AMD64",
    }[target]
    local_cases = (
        [
            {
                "case": "apfs",
                "status": "passed",
                "filesystem_kind": "apfs",
                "support_level": "verified_local",
                "reason": "verified",
            },
            {
                "case": "hfs_plus",
                "status": "passed",
                "filesystem_kind": "hfs",
                "support_level": "verified_local",
                "reason": "verified",
            },
        ]
        if system == "Darwin"
        else [
            {
                "case": "ntfs",
                "status": "passed",
                "filesystem_kind": "ntfs",
                "support_level": "verified_local",
                "reason": "verified",
            }
        ]
    )
    local_cases.append(
        {
            "case": "exfat",
            "status": "unverified",
            "filesystem_kind": "exfat",
            "support_level": "best_effort_unverified",
            "reason": "no independent exFAT volume was supplied on this host",
        }
    )
    environment = {"platform_system": system, "identity": target}
    sources = load_platform_sources(verify_files=False)
    return {
        "receipt_schema": PLATFORM_RECEIPT_SCHEMA,
        "target": target,
        "git_commit": COMMIT,
        "platform": {
            "system": system,
            "machine": machine,
            "release": "test",
            "version": "test",
            "native_process": True,
            "machine_name": target,
            "cpu_model": machine,
        },
        "environment": environment,
        "verification": {
            "full": {"mode": "full", "status": "passed", "output_sha256": "a" * 64},
        },
        "platform_cohort_sha256": cohort_sha256(),
        "source_sha256s": [s.source_sha256 for s in sources],
        "platform_io": {
            "schema": PLATFORM_IO_RESULT_SCHEMA,
            "cohort_sha256": cohort_sha256(),
            "accuracy_verdict": "not_assessed",
            "sources": [
                dict(s.expected_metadata(), terminal_status="approved_auto", official_tiff_count=s.count,
                     decoded_pixel_sha256s=["b"*64]*s.count, pixels_and_metadata_match=True) for s in sources
            ],
            "orientation_integrations": [
                dict(derived_from=sources[0].sample_id, orientation=t, status="approved_auto",
                     output_orientation=1, output_tiff_count=sources[0].count, canonical_pixels_match=True)
                for t in (3, 8)
            ],
        },
        "filesystems": {"platform_system": system, "cases": local_cases, "schema": FILESYSTEM_RESULT_SCHEMA},
        "installer_validation": {
            "read_only_dependency_check": "passed",
            "destructive_missing_update_uninstall_matrix": "external_disposable_host_only",
            "homebrew_reuse_test": "read_only_only",
        },
        "performance_receipt": {
            "file_name": performance_name,
            "sha256": performance_sha,
            "receipt_schema": PERFORMANCE_RECEIPT_SCHEMA,
            "git_commit": COMMIT,
        },
    }


class PlatformReceiptContractTests(unittest.TestCase):
    @staticmethod
    def record(target=TARGET_APPLE_SILICON):
        return _receipt(target, f"{target}.performance_receipt.json", "a"*64)

    def test_incomplete_or_conflicting_measurements_are_rejected(self):
        for change in (
            lambda r: r["platform_io"].pop("sources"),
            lambda r: r["platform_io"]["sources"].reverse(),
            lambda r: r["platform_io"]["sources"].pop(),
            lambda r: r["platform_io"]["sources"][0].update(orientation=True),
            lambda r: r["platform_io"]["sources"][1].update(source_sha256="e"*64),
            lambda r: r["platform_io"]["sources"][2].update(official_tiff_count=0),
            lambda r: r["platform_io"]["sources"][3].update(resolution=[2000., 2000.]),
            lambda r: r["platform_io"]["sources"][4].update(pixels_and_metadata_match=1),
            lambda r: r["platform_io"]["sources"][5]["decoded_pixel_sha256s"].pop(),
            lambda r: r["platform_io"]["sources"][5].update(compression="NONE"),
            lambda r: r["platform_io"]["orientation_integrations"].clear(),
            lambda r: r["platform_io"]["orientation_integrations"][0].update(orientation=8),
            lambda r: r["platform_io"]["orientation_integrations"][1].update(canonical_pixels_match=False),
            lambda r: r["platform_io"]["orientation_integrations"][1].update(output_orientation=True),
            lambda r: r["filesystems"]["cases"].insert(0, r["filesystems"]["cases"][0]),
            lambda r: r["filesystems"]["cases"][0].update(filesystem_kind="hfs"),
            lambda r: r["filesystems"]["cases"][1].update(filesystem_kind="apfs"),
            lambda r: r["filesystems"]["cases"][-1].update(status="passed"),
            lambda r: r["verification"]["full"].update(mode="staged"),
            lambda r: r["verification"]["full"].pop("output_sha256"),
            lambda r: r["installer_validation"].pop("homebrew_reuse_test"),
            lambda r: r["installer_validation"].update(destructive_missing_update_uninstall_matrix="passed"),
            lambda r: r["platform"].update(native_process=False),
            lambda r: r["performance_receipt"].update(sha256="z"*64),
            lambda r: r["performance_receipt"].update(file_name="../other.performance_receipt.json"),
        ):
            with self.subTest(line=change.__code__.co_firstlineno):
                record = self.record()
                change(record)
                with self.assertRaises(ValueError):
                    validate_platform_receipt(record, expected_commit=COMMIT)

    def test_review_needs_exact_copy_and_orientation_uses_first_approved_user_path(self):
        record = self.record()
        io = record["platform_io"]
        first, _, third = io["sources"][:3]
        first.pop("pixels_and_metadata_match")
        first.pop("decoded_pixel_sha256s")
        first.update(terminal_status="needs_review", official_tiff_count=0, review_copy_sha256=first["source_sha256"])
        with self.assertRaisesRegex(ValueError, "Orientation"):
            validate_platform_receipt(record, expected_commit=COMMIT)
        for entry in io["orientation_integrations"]:
            entry.update(derived_from=third["sample_id"], output_tiff_count=third["count"])
        validate_platform_receipt(record, expected_commit=COMMIT)
        first.update(review_copy_sha256="1"*64)
        with self.assertRaisesRegex(ValueError, "Review"):
            validate_platform_receipt(record, expected_commit=COMMIT)

    def test_different_timing_machine_and_translated_process_do_not_count(self):
        record = self.record()
        with self.assertRaisesRegex(ValueError, "hosts"):
            validate_performance_host(record, dict(environment=record["environment"],
                hardware=dict(machine_name="other", cpu_model="arm64"), receipt_schema=PERFORMANCE_RECEIPT_SCHEMA))
        for system, probe, answer in [("Darwin", "_mac_translated", True), ("Windows", "_windows_native_x64", False)]:
            with (mock.patch.object(platform, "machine", return_value="x86_64"),
                  mock.patch.object(platform, "system", return_value=system),
                  mock.patch(f"tools.regression.platform_receipt.{probe}", return_value=answer)):
                with self.assertRaisesRegex(ValueError, "translated"):
                    actual_target()

    @unittest.skipUnless(platform.system() in ("Windows", "Darwin"), "platform host required")
    def test_native_host_probe(self):
        machine = platform.machine().casefold()
        if platform.system() == "Darwin":
            target = TARGET_INTEL_MAC if machine == "x86_64" else TARGET_APPLE_SILICON
        else:
            target = TARGET_WINDOWS_X64
        self.assertEqual(actual_target(), target)

    def test_failed_performance_gate_preserves_completed_evidence(self) -> None:
        record = {"git_commit": COMMIT, "production_gate": {"passed": False}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "performance.json"
            with (
                mock.patch("tools.regression.platform_receipt.build_receipt", return_value=record) as build,
                mock.patch("tools.regression.platform_receipt.validate_receipt", side_effect=ValueError("Gate failed")),
            ):
                with self.assertRaisesRegex(ValueError, "Gate failed"):
                    _load_or_build_performance(path, COMMIT)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), record)
                with self.assertRaisesRegex(ValueError, "Gate failed"):
                    _load_or_build_performance(path, COMMIT)
                build.assert_called_once_with()

    def test_existing_performance_receipt_is_never_silently_rebuilt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "performance.json"
            path.write_text("not json", encoding="utf-8")
            with (
                mock.patch(
                    "tools.regression.platform_receipt.build_receipt"
                ) as build,
                self.assertRaises(json.JSONDecodeError),
            ):
                _load_or_build_performance(path, COMMIT)
            build.assert_not_called()

    def test_verifier_receipt_hashes_the_completed_output(self) -> None:
        output = "full verifier passed\n"
        with (
            mock.patch(
                "tools.regression.platform_receipt.shutil.which",
                return_value="/bin/bash",
            ),
            mock.patch(
                "tools.regression.platform_receipt.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=output),
            ),
        ):
            receipt = _run_verifier("full")
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(
            receipt["output_sha256"],
            hashlib.sha256(output.encode("utf-8")).hexdigest(),
        )

    def test_receipt_target_is_derived_and_not_a_cli_argument(self) -> None:
        source = Path("tools/regression/platform_receipt.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("platform.system()", source)
        self.assertIn("platform.machine()", source)
        self.assertNotIn('add_argument("--target"', source)

    def test_platform_check_requires_one_real_target_of_each_kind(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = []
            for target in (
                TARGET_APPLE_SILICON,
                TARGET_INTEL_MAC,
                TARGET_WINDOWS_X64,
            ):
                performance = root / f"{target}.performance_receipt.json"
                performance.write_text(
                    json.dumps(
                        {
                            "environment": {
                                "platform_system": (
                                    "Darwin"
                                    if target != TARGET_WINDOWS_X64
                                    else "Windows"
                                ),
                                "identity": target,
                            },
                            "receipt_schema": PERFORMANCE_RECEIPT_SCHEMA,
                            "hardware": {"machine_name": target, "cpu_model": self.record(target)["platform"]["cpu_model"]},
                        }
                    ),
                    encoding="utf-8",
                )
                digest = hashlib.sha256(performance.read_bytes()).hexdigest()
                receipt_path = root / f"{target}.platform_receipt.json"
                receipt_path.write_text(
                    json.dumps(_receipt(target, performance.name, digest)),
                    encoding="utf-8",
                )
                records.append(receipt_path)
            with mock.patch(
                "tools.regression.platform_check.validate_performance_receipt"
            ) as validate_performance:
                result = check_platform_receipts(records, expected_commit=COMMIT)
            self.assertEqual(len(result), 3)
            self.assertEqual(validate_performance.call_count, 3)

            duplicate_path = root / "duplicate.json"
            duplicate_path.write_text(records[0].read_text(), encoding="utf-8")
            duplicate = [records[0], duplicate_path, records[2]]
            with mock.patch(
                "tools.regression.platform_check.validate_performance_receipt"
            ):
                with self.assertRaisesRegex(ValueError, "Apple Silicon, Intel macOS"):
                    check_platform_receipts(duplicate, expected_commit=COMMIT)

    def test_intel_receipt_uses_macos_filesystem_contract(self) -> None:
        record = self.record(TARGET_INTEL_MAC)
        validate_platform_receipt(record, expected_commit=COMMIT)

    def test_platform_validator_rejects_a_forged_machine(self) -> None:
        record = self.record(TARGET_WINDOWS_X64)
        record["platform"]["machine"] = "arm64"
        with self.assertRaisesRegex(ValueError, "identity is invalid"):
            validate_platform_receipt(record, expected_commit=COMMIT)

    def test_platform_validator_rejects_a_missing_exfat_fact(self) -> None:
        record = self.record()
        record["filesystems"]["cases"] = [
            item
            for item in record["filesystems"]["cases"]
            if item["case"] != "exfat"
        ]
        with self.assertRaisesRegex(ValueError, "identity is invalid"):
            validate_platform_receipt(record, expected_commit=COMMIT)


if __name__ == "__main__":
    unittest.main()
