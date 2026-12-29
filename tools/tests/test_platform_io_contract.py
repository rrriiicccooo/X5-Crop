from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
import tifffile

from tools.regression.platform_io import (
    EXPECTED_SAMPLE_IDS,
    _verify_outputs,
    raw_raster_for_orientation,
    load_platform_sources,
)
from x5crop.geometry.affine import AffineCoordinateTransform
from x5crop.io.tiff import read_tiff_profile, tiff_write_kwargs
from x5crop.output.publication import FreshOutputDirectory, FreshOutputError


class PlatformIoContractTests(unittest.TestCase):
    def test_decoded_pixels_must_match_the_original_sampling_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "source.tif"
            output = root / "output"
            output.mkdir()
            pixels = np.arange(8*10*3, dtype=np.uint16).reshape(8, 10, 3)
            tifffile.imwrite(path, pixels, photometric="rgb", metadata=None, resolution=(2000, 2000))
            source = replace(load_platform_sources(verify_files=False)[0], source_path=path, count=1)
            authority = dict(left=0, top=0, right=10, bottom=8)
            final = {
                "deskew_assessment": {"transform": asdict(AffineCoordinateTransform.identity(10, 8))},
                "final_boxes": [dict(left=2, top=1, right=9, bottom=7)],
                "output_footprints": [{"sampling_authority_box": authority}],
            }
            report = {"decision": {"status": "approved_auto"},
                      "output": {"output_files": ["photo.tif"], "finalization": final}}
            photo = output / "photo.tif"
            settings = tiff_write_kwargs(read_tiff_profile(path)[0])
            expected = pixels[1:7, 2:9].copy()
            tifffile.imwrite(photo, expected, **settings)
            result = _verify_outputs(source, output, report)
            self.assertEqual(result["decoded_pixel_sha256s"], [hashlib.sha256(expected).hexdigest()])
            expected[0, 0, 0] += 1
            tifffile.imwrite(photo, expected, **settings)
            with self.assertRaisesRegex(ValueError, "decoded pixels"):
                _verify_outputs(source, output, report)
            (output / "extra.tif").write_bytes(photo.read_bytes())
            with self.assertRaisesRegex(ValueError, "TIFF set"):
                _verify_outputs(source, output, report)

    def test_review_rechecks_original_bytes_without_counting_the_copy_as_a_crop(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            copy = output / "needs_review" / "scan.tif"
            copy.parent.mkdir()
            copy.write_bytes(b"unchanged scan")
            source = replace(load_platform_sources(verify_files=False)[0],
                             source_sha256=hashlib.sha256(copy.read_bytes()).hexdigest())
            report = {"decision": {"status": "needs_review"},
                      "output": {"output_files": [], "review_copy": "needs_review/scan.tif"}}
            self.assertEqual(_verify_outputs(source, output, report), {"review_copy_sha256": source.source_sha256})
            copy.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Review copy"):
                _verify_outputs(source, output, report)

    def test_platform_cohort_has_six_sha_bound_responsibilities(self) -> None:
        sources = load_platform_sources(verify_files=False)
        self.assertEqual(tuple(item.sample_id for item in sources), EXPECTED_SAMPLE_IDS)
        self.assertEqual({item.role for item in sources}, {"io_only", "user_path"})
        self.assertTrue(all(len(item.source_sha256) == 64 for item in sources))

    def test_orientation_3_and_8_inverse_rasters_restore_domain(self) -> None:
        canonical = np.arange(3 * 4 * 3, dtype=np.uint16).reshape(3, 4, 3)
        self.assertEqual(raw_raster_for_orientation(canonical, 3).shape, canonical.shape)
        self.assertEqual(raw_raster_for_orientation(canonical, 8).shape, (4, 3, 3))

    def test_platform_publication_refuses_existing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "output"
            with FreshOutputDirectory(target) as publication:
                assert publication.staging is not None
                (publication.staging / "result").write_text("ok", encoding="utf-8")
                publication.publish()
            with self.assertRaises(FreshOutputError):
                with FreshOutputDirectory(target):
                    pass


if __name__ == "__main__":
    unittest.main()
