from __future__ import annotations

import errno
from functools import lru_cache
import os
import shutil
import sys
from pathlib import Path

from ..output.naming import portable_component


_CLONE_NOOWNERCOPY = 0x0002  # Darwin sys/clonefile.h


@lru_cache(maxsize=1)
def _review_clone_operation():
    if sys.platform != "darwin":
        return None
    from ctypes import CDLL, c_char_p, c_int

    try:
        clone = CDLL(None, use_errno=True).clonefile
    except (AttributeError, OSError):
        return None
    clone.argtypes = (c_char_p, c_char_p, c_int)
    clone.restype = c_int
    return clone


def _clone_review_file(source: Path, target: Path) -> bool:
    clone = _review_clone_operation()
    if clone is None or not source.is_file():
        return False
    if clone(os.fsencode(source), os.fsencode(target), _CLONE_NOOWNERCOPY) != 0:
        from ctypes import get_errno

        error = get_errno()
        if error in (errno.EXDEV, errno.ENOTSUP, errno.ENOSYS, errno.EPERM, errno.EACCES):
            return False
        raise OSError(error, os.strerror(error), source, None, target)
    try:
        shutil.copystat(source, target)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return True


def review_directory_for(output_dir: Path) -> Path:
    return output_dir / "needs_review"


def copy_for_review(
    input_file: Path,
    review_dir: Path,
    *,
    portable_stem: str,
    input_ordinal: int,
) -> Path:
    review_dir.mkdir(parents=True, exist_ok=True)
    target = review_dir / portable_component(
        portable_stem,
        input_ordinal=input_ordinal,
        suffix=input_file.suffix.lower(),
    ).value
    if target.exists():
        raise FileExistsError(f"review target was not fresh: {target}")
    if not _clone_review_file(input_file, target):
        shutil.copy2(input_file, target)
    return target
