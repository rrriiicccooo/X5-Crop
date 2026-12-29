"""Generate a clean-tree receipt from the real macOS or Windows host."""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from typing import Any, Sequence

from .environment_identity import verification_environment_identity
from .file_identity import is_sha256
from .performance_hardware import machine_identity
from .performance import (
    DEFAULT_RECEIPT_PATH,
    PERFORMANCE_RECEIPT_SCHEMA,
    build_receipt,
    validate_receipt,
)
from .platform_filesystems import run_platform_filesystem_validation, validate_platform_filesystems
from .platform_io import (
    cohort_sha256 as platform_cohort_sha256,
    load_platform_sources,
    run_platform_io_validation,
    validate_platform_io,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_RECEIPT_SCHEMA = "x5crop_platform_receipt_v4"
DEFAULT_PLATFORM_ROOT = PROJECT_ROOT / "build" / "v5-platform"
TARGET_APPLE_SILICON = "apple_silicon_macos"
TARGET_INTEL_MAC = "intel_macos"
TARGET_WINDOWS_X64 = "windows_x64"
_TARGETS = {
    TARGET_APPLE_SILICON: ("Darwin", {"arm64", "aarch64"}),
    TARGET_INTEL_MAC: ("Darwin", {"x86_64", "amd64"}),
    TARGET_WINDOWS_X64: ("Windows", {"amd64", "x86_64"}),
}
_INSTALLER_SCOPE = {
    "read_only_dependency_check": "passed",
    "destructive_missing_update_uninstall_matrix": "external_disposable_host_only",
    "homebrew_reuse_test": "read_only_only",
}


def _git(*args: str) -> str:
    return subprocess.run(
        ("git", *args),
        cwd=PROJECT_ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout.strip()


def clean_commit() -> str:
    if _git("status", "--porcelain"):
        raise ValueError("platform receipt requires a clean worktree")
    commit = _git("rev-parse", "HEAD")
    if len(commit) != 40:
        raise ValueError("platform receipt requires one full Git commit")
    return commit


def _mac_translated() -> bool:
    # Query this interpreter, not a child process which may select a different architecture.
    value = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    probe = ctypes.CDLL(None, use_errno=True).sysctlbyname
    probe.argtypes = (ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                      ctypes.c_void_p, ctypes.c_size_t)
    probe.restype = ctypes.c_int
    if probe(b"sysctl.proc_translated", ctypes.byref(value), ctypes.byref(size), None, 0):
        if ctypes.get_errno() == errno.ENOENT:  # native macOS without Rosetta support
            return False
        raise ValueError("cannot confirm native macOS process")
    if size.value != ctypes.sizeof(value) or value.value not in (0, 1):
        raise ValueError("invalid macOS process translation state")
    return bool(value.value)


def _windows_native_x64() -> bool:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    current = kernel.GetCurrentProcess
    current.restype = ctypes.c_void_p
    query = kernel.IsWow64Process2
    query.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort))
    query.restype = ctypes.c_int
    process, native = ctypes.c_ushort(), ctypes.c_ushort()
    if not query(current(), ctypes.byref(process), ctypes.byref(native)):
        raise ValueError("cannot confirm Windows process and native machine")
    return process.value == 0 and native.value == 0x8664  # UNKNOWN process, native AMD64


def actual_target() -> str:
    system = platform.system()
    machine = platform.machine().casefold()
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        for target, (name, machines) in _TARGETS.items():
            if system == name and machine in machines:
                if (_windows_native_x64() if system == "Windows" else not _mac_translated()):
                    return target
    raise ValueError(f"unsupported or translated receipt host: {system} {machine}")


def _run_verifier(mode: str) -> dict[str, str]:
    bash = shutil.which("bash")
    if bash is None:
        raise ValueError("platform verification requires Git Bash or bash")
    completed = subprocess.run(
        (bash, str(PROJECT_ROOT / "tools/verify"), mode),
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(
            f"tools/verify {mode} failed:\n{completed.stdout[-8000:]}"
        )
    return {
        "mode": mode,
        "status": "passed",
        "output_sha256": hashlib.sha256(completed.stdout.encode("utf-8")).hexdigest(),
    }


def _read_only_installer_check() -> dict[str, str]:
    completed = subprocess.run(
        (
            sys.executable,
            str(PROJECT_ROOT / "tools/install/dependency_manager.py"),
            "check",
            "--contract",
            str(PROJECT_ROOT / "tools/install/dependencies.toml"),
            "--quiet",
        ),
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(
            "read-only dependency/installer capability check failed:\n"
            + completed.stdout[-4000:]
        )
    return dict(_INSTALLER_SCOPE)


def _load_or_build_performance(path: Path, commit: str) -> dict[str, Any]:
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf-8"))
        validate_receipt(record, expected_commit=commit)
        return record
    record = build_receipt()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    # Keep completed measurements even when their Gate fails, matching the
    # standalone performance entrypoint. Validation still blocks the platform
    # receipt; a failed run must not discard its profiling evidence.
    validate_receipt(record, expected_commit=commit)
    return record


def build_platform_receipt(
    *,
    expected_commit: str | None,
    output: Path | None,
    performance_receipt: Path,
) -> tuple[Path, dict[str, Any]]:
    commit = clean_commit()
    if expected_commit is not None and commit != expected_commit:
        raise ValueError("current HEAD does not match the expected platform commit")
    target = actual_target()
    verifier_full = _run_verifier("full")
    performance_record = _load_or_build_performance(performance_receipt, commit)
    platform_io = run_platform_io_validation()
    filesystems = run_platform_filesystem_validation()
    environment = verification_environment_identity()
    sources = load_platform_sources(verify_files=True)
    destination = (
        output.resolve()
        if output is not None
        else DEFAULT_PLATFORM_ROOT / f"{target}.platform_receipt.json"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    associated_performance = destination.with_name(
        f"{target}.performance_receipt.json"
    )
    if destination in (associated_performance, performance_receipt.resolve()):
        raise ValueError("platform and performance records require separate files")
    encoded_performance = (json.dumps(performance_record, ensure_ascii=False, indent=2) + "\n").encode()
    record = {
        "receipt_schema": PLATFORM_RECEIPT_SCHEMA,
        "target": target,
        "git_commit": commit,
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "release": platform.release(),
            "version": platform.version(),
            "native_process": True,
            **machine_identity(),
        },
        "environment": environment,
        "verification": {
            "full": verifier_full,
        },
        "platform_cohort_sha256": platform_cohort_sha256(),
        "source_sha256s": [source.source_sha256 for source in sources],
        "platform_io": platform_io,
        "filesystems": filesystems,
        "installer_validation": _read_only_installer_check(),
        "performance_receipt": {
            "file_name": associated_performance.name,
            "sha256": hashlib.sha256(encoded_performance).hexdigest(),
            "receipt_schema": performance_record["receipt_schema"],
            "git_commit": performance_record["git_commit"],
        },
    }
    validate_platform_receipt(record, expected_commit=commit)
    validate_performance_host(record, performance_record)
    if clean_commit() != commit:
        raise ValueError("checkout changed during platform verification")
    associated_performance.write_bytes(encoded_performance)
    destination.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination, record


def validate_platform_receipt(
    record: object,
    *,
    expected_commit: str,
) -> dict[str, Any]:
    fields = {
        "receipt_schema", "target", "git_commit", "platform", "environment",
        "verification", "platform_cohort_sha256", "source_sha256s", "platform_io",
        "filesystems", "installer_validation", "performance_receipt",
    }
    if (not isinstance(record, dict) or set(record) != fields
            or not isinstance(record["target"], str) or record["target"] not in _TARGETS):
        raise ValueError("platform receipt identity is invalid")
    sources = load_platform_sources(verify_files=False)
    target = record["target"]
    system, machines = _TARGETS[target]
    host = record["platform"]
    verification = record["verification"]
    full = verification.get("full") if isinstance(verification, dict) else None
    perf = record["performance_receipt"]
    if (
        record["receipt_schema"] != PLATFORM_RECEIPT_SCHEMA
        or re.fullmatch("[0-9a-f]{40}", expected_commit) is None
        or record["git_commit"] != expected_commit
        or not isinstance(host, dict)
        or set(host) != {"system", "machine", "release", "version", "native_process", "machine_name", "cpu_model"}
        or host["system"] != system
        or not isinstance(host["machine"], str) or host["machine"].casefold() not in machines
        or host["native_process"] is not True
        or any(not isinstance(host[k], str) or not host[k].strip()
               for k in ("release", "version", "machine_name", "cpu_model"))
        or not isinstance(record["environment"], dict)
        or record["environment"].get("platform_system") != system
        or record["platform_cohort_sha256"] != platform_cohort_sha256()
        or record["source_sha256s"] != [source.source_sha256 for source in sources]
        or not isinstance(full, dict) or set(verification) != {"full"}
        or set(full) != {"mode", "status", "output_sha256"}
        or full["mode"] != "full" or full["status"] != "passed" or not is_sha256(full["output_sha256"])
        or record["installer_validation"] != _INSTALLER_SCOPE
        or not isinstance(perf, dict) or set(perf) != {"git_commit", "file_name", "receipt_schema", "sha256"}
        or perf["receipt_schema"] != PERFORMANCE_RECEIPT_SCHEMA or perf["git_commit"] != expected_commit
        or perf["file_name"] != f"{target}.performance_receipt.json" or not is_sha256(perf["sha256"])
    ):
        raise ValueError("platform receipt identity is invalid")
    validate_platform_io(record["platform_io"], sources)
    validate_platform_filesystems(record["filesystems"], system)
    return record


def validate_performance_host(record: dict[str, Any], performance: dict[str, Any]) -> None:
    """A clean commit may still have been timed on an entirely different host."""
    if (performance.get("receipt_schema") != record["performance_receipt"]["receipt_schema"]
            or performance.get("environment") != record["environment"]
            or any(performance["hardware"][k] != record["platform"][k] for k in ("machine_name", "cpu_model"))):
        raise ValueError("platform and performance hosts or environments differ")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-commit")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--performance-receipt",
        type=Path,
        default=DEFAULT_RECEIPT_PATH,
    )
    args = parser.parse_args(argv)
    destination, record = build_platform_receipt(
        expected_commit=args.expected_commit,
        output=args.output,
        performance_receipt=args.performance_receipt.resolve(),
    )
    print(f"platform receipt: {record['target']} {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
