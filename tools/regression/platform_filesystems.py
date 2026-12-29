"""Verify fresh-directory publication on supported development platforms."""

from __future__ import annotations

from pathlib import Path
import platform
import plistlib
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from x5crop.output.publication import FreshOutputDirectory, FreshOutputError

from .filesystem_identity import OutputSupportLevel, identify_filesystem


FILESYSTEM_RESULT_SCHEMA = "x5crop_platform_filesystem_result_v2"
_KINDS = {"apfs": ("apfs",), "hfs_plus": ("hfs", "hfs+"), "ntfs": ("ntfs",)}


def _exercise_publication(parent: Path) -> None:
    target = parent / "x5_crop_output"
    with FreshOutputDirectory(target) as publication:
        assert publication.staging is not None
        (publication.staging / "result.txt").write_text("complete", encoding="utf-8")
        publication.publish()
    if (target / "result.txt").read_text(encoding="utf-8") != "complete":
        raise ValueError("fresh output publication was incomplete")
    try:
        with FreshOutputDirectory(target):
            pass
    except FreshOutputError:
        return
    raise ValueError("existing output target was not refused")


def _verify_volume(parent: Path, case: str) -> dict[str, str]:
    identity = identify_filesystem(parent)
    if (identity.support_level != OutputSupportLevel.VERIFIED_LOCAL
            or identity.filesystem_kind not in _KINDS[case]):
        raise ValueError(f"expected a verified local {case} volume, got {identity.filesystem_kind}")
    _exercise_publication(parent)
    return {
        "case": case,
        "status": "passed",
        "filesystem_kind": identity.filesystem_kind,
        "support_level": identity.support_level.value,
        "reason": identity.reason,
    }


def _unverified_exfat_record() -> dict[str, str]:
    """Keep exFAT visible without pretending this host verified it."""

    return {
        "case": "exfat",
        "status": "unverified",
        "filesystem_kind": "exfat",
        "support_level": OutputSupportLevel.BEST_EFFORT_UNVERIFIED.value,
        "reason": "no independent exFAT volume was supplied on this host",
    }


def validate_platform_filesystems(result: object, system: str) -> None:
    local = ("apfs", "hfs_plus") if system == "Darwin" else ("ntfs",)
    if (not isinstance(result, dict) or set(result) != {"schema", "platform_system", "cases"}
            or result["schema"] != FILESYSTEM_RESULT_SCHEMA or result["platform_system"] != system
            or not isinstance(result["cases"], list) or len(result["cases"]) != len(local)+1
            or result["cases"][-1] != _unverified_exfat_record()):
        raise ValueError("platform filesystem identity is invalid")
    for case, row in zip(local, result["cases"][:-1], strict=True):
        if (not isinstance(row, dict)
                or set(row) != {"case", "status", "filesystem_kind", "support_level", "reason"}
                or row["case"] != case or row["status"] != "passed" or row["filesystem_kind"] not in _KINDS[case]
                or row["support_level"] != OutputSupportLevel.VERIFIED_LOCAL.value
                or not isinstance(row["reason"], str) or not row["reason"].strip()):
            raise ValueError(f"platform {case} identity is invalid")


def _darwin_hfs_case() -> dict[str, str]:
    with TemporaryDirectory(prefix="x5crop-hfs-contract-") as temporary:
        image = Path(temporary) / "x5crop-hfs.dmg"
        subprocess.run(
            ("hdiutil", "create", "-size", "128m", "-fs", "HFS+", "-volname", "X5CropHFSContract", str(image)),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        attached = subprocess.run(
            ("hdiutil", "attach", "-nobrowse", "-plist", str(image)),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        mounts = tuple(
            Path(str(item["mount-point"]))
            for item in plistlib.loads(attached.stdout).get("system-entities", ())
            if "mount-point" in item
        )
        if len(mounts) != 1:
            raise ValueError("HFS+ validation image did not expose one mount")
        mount = mounts[0]
        try:
            return _verify_volume(mount, "hfs_plus")
        finally:
            subprocess.run(
                ("hdiutil", "detach", str(mount)),
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )


def run_platform_filesystem_validation() -> dict[str, Any]:
    system = platform.system()
    if system not in {"Darwin", "Windows"}:
        raise ValueError("platform filesystem receipts require macOS or Windows")
    cases: list[dict[str, str]] = []
    with TemporaryDirectory(prefix="x5crop-filesystem-contract-") as temporary:
        parent = Path(temporary)
        expected = "apfs" if system == "Darwin" else "ntfs"
        cases.append(_verify_volume(parent, expected))
    if system == "Darwin":
        cases.append(_darwin_hfs_case())
    cases.append(_unverified_exfat_record())
    return {
        "schema": FILESYSTEM_RESULT_SCHEMA,
        "platform_system": system,
        "cases": cases,
    }
