from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from x5crop.export import review


class ReviewCopyContractTest(TestCase):
    def test_ordinary_copy_is_retained_without_clone_support(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "source.tif"
            source.write_bytes(b"independent review data")
            with patch.object(review, "_review_clone_operation", return_value=None), patch.object(
                review.shutil, "copy2", wraps=shutil.copy2,
            ) as copy:
                target = review.copy_for_review(source, folder / "needs_review", portable_stem="source", input_ordinal=1)
            copy.assert_called_once_with(source, target)
            self.assertEqual(target.read_bytes(), source.read_bytes())

    @skipUnless(sys.platform == "darwin", "requires the macOS clone operation")
    def test_native_clone_keeps_original_and_review_independent(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "source.tif"
            target = folder / "review.tif"
            source.write_bytes(b"original review data")
            source.chmod(0o640)
            if not review._clone_review_file(source, target):
                self.skipTest("the temporary filesystem does not support cloning")
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(target.stat().st_mode, source.stat().st_mode)
            self.assertEqual(target.stat().st_mtime_ns, source.stat().st_mtime_ns)
            self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
            target.write_bytes(b"edited independently")
            self.assertEqual(source.read_bytes(), b"original review data")
            with self.assertRaises(FileExistsError):
                review._clone_review_file(source, target)
            self.assertEqual(target.read_bytes(), b"edited independently")
