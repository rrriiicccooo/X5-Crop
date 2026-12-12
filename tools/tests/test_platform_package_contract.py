from __future__ import annotations

from pathlib import Path
import unittest

from tools.regression.performance_identity import load_performance_sources
from tools.regression.platform_io import load_platform_sources
from tools.regression.platform_package import _required_sources

ROOT = Path(__file__).resolve().parents[2]


class PlatformPackageContractTests(unittest.TestCase):
    def test_intel_command_is_a_thin_guard_over_the_unique_verifier(self) -> None:
        command = (
            ROOT / "tools/platform/X5_Crop_Intel_validate.command"
        ).read_text(encoding="utf-8")
        self.assertIn('"$(uname -m)" != "x86_64"', command)
        self.assertIn("git status --porcelain", command)
        self.assertIn("git rev-parse HEAD", command)
        self.assertIn(
            'exec bash tools/verify platform --expected-commit "$expected_commit"',
            command,
        )
        for duplicate in ("unittest", "platform_io", "performance.py"):
            self.assertNotIn(duplicate, command)

    def test_intel_manifest_covers_both_platform_io_and_production_performance(self) -> None:
        sources = (*load_platform_sources(verify_files=False),
                   *load_performance_sources(verify_source_files=False))
        expected = {source.source_path.relative_to(ROOT).as_posix(): source.source_sha256 for source in sources}
        manifest = _required_sources()
        self.assertEqual(len(manifest), len(expected))
        self.assertEqual({row["source_relative_path"]: row["source_sha256"] for row in manifest}, expected)


if __name__ == "__main__":
    unittest.main()
