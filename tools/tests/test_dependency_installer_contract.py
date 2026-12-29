from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tools.install import dependency_manager as manager
from tools.install.dependency_manager import (
    RECEIPT_SCHEMA,
    DependencyState,
    pip_package_for_record,
    build_uninstall_plan,
    check_dependencies,
    fresh_installed_packages,
    install_dependencies,
    load_dependency_contract,
    uninstall_dependencies,
)


ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "tools/install/dependencies.toml"


class DependencyInstallerContractTest(unittest.TestCase):
    def test_installer_receipt_revision_is_current_only(self) -> None:
        self.assertEqual(RECEIPT_SCHEMA, "x5crop_user_dependencies_v4")

    @staticmethod
    def _states(
        *,
        opencv_version: str | None = "5.0.0",
        opencv_provider: str = "homebrew",
    ) -> tuple[DependencyState, ...]:
        contract = load_dependency_contract(CONTRACT_PATH)
        states: list[DependencyState] = []
        for pin in contract.dependencies:
            version = (
                opencv_version if pin.name == "opencv" else pin.module_version
            )
            states.append(
                DependencyState(
                    name=pin.name,
                    module=pin.module,
                    available=version is not None,
                    module_version=version,
                    module_origin=(
                        None
                        if version is None
                        else f"/provider/{pin.name}/__init__.py"
                    ),
                    provider=(
                        "missing" if version is None else (
                            opencv_provider if pin.name == "opencv" else "external"
                        )
                    ),
                    package=(
                        None
                        if version is None
                        else (
                            "opencv"
                            if pin.name == "opencv" and opencv_provider == "homebrew"
                            else pin.pip_distribution
                        )
                    ),
                    package_version=version,
                )
            )
        return tuple(states)

    def test_dependency_contract_is_capability_based_not_platform_bound(self) -> None:
        contract = load_dependency_contract(CONTRACT_PATH)
        self.assertEqual(
            tuple(
                (
                    pin.name,
                    pin.module,
                    pin.pip_distribution,
                    pin.homebrew_formula,
                )
                for pin in contract.dependencies
            ),
            (
                ("numpy", "numpy", "numpy", "numpy"),
                ("scipy", "scipy", "scipy", "scipy"),
                ("opencv", "cv2", "opencv-python-headless", "opencv"),
                ("tifffile", "tifffile", "tifffile", None),
                ("imagecodecs", "imagecodecs", "imagecodecs", None),
                ("pillow", "PIL", "Pillow", "pillow"),
            ),
        )
        text = CONTRACT_PATH.read_text(encoding="utf-8")
        self.assertNotIn("Darwin", text)
        self.assertNotIn("Windows", text)
        self.assertNotIn("Linux", text)

    def test_fresh_version_lookup_uses_a_new_interpreter(self) -> None:
        packages = fresh_installed_packages({"pip": "pip"})
        self.assertTrue(packages["pip"]["version"])

    def test_installer_avoids_source_builds_and_persistent_wheel_cache(self) -> None:
        source = (ROOT / "tools/install/dependency_manager.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"--only-binary=:all:"', source)
        self.assertIn('"--no-cache-dir"', source)
        self.assertIn('"--no-deps"', source)
        self.assertIn('"--user"', source)

    def test_exact_usable_dependencies_are_reused_without_any_install(self) -> None:
        states = self._states()
        with tempfile.TemporaryDirectory() as temporary:
            receipt = Path(temporary) / "receipt.json"
            with (
                mock.patch(
                    "tools.install.dependency_manager.inspect_dependency_states",
                    return_value=states,
                ),
                mock.patch(
                    "tools.install.dependency_manager._install_with_pip"
                ) as pip_install,
                mock.patch(
                    "tools.install.dependency_manager._update_homebrew_formula"
                ) as brew_update,
            ):
                result = install_dependencies(
                    CONTRACT_PATH,
                    receipt,
                    break_system_packages=False,
                )
                receipt_text = receipt.read_text()
        self.assertEqual(result, 0)
        pip_install.assert_not_called()
        brew_update.assert_not_called()
        self.assertIn('"action": "reused"', receipt_text)

    def test_read_only_check_distinguishes_ready_from_needs_action(self) -> None:
        with mock.patch(
            "tools.install.dependency_manager.inspect_dependency_states",
            side_effect=(
                self._states(),
                self._states(opencv_version=None),
            ),
        ):
            self.assertEqual(check_dependencies(CONTRACT_PATH, quiet=True), 0)
            self.assertEqual(check_dependencies(CONTRACT_PATH, quiet=True), 1)

    def test_missing_dependency_uses_minimal_user_pip_install(self) -> None:
        before = self._states(opencv_version=None)
        after = self._states(opencv_provider="pip")
        with tempfile.TemporaryDirectory() as temporary:
            receipt = Path(temporary) / "receipt.json"
            with (
                mock.patch(
                    "tools.install.dependency_manager.inspect_dependency_states",
                    side_effect=(before, after),
                ),
                mock.patch(
                    "tools.install.dependency_manager.installed_packages",
                    return_value={},
                ),
                mock.patch(
                    "tools.install.dependency_manager.fresh_installed_packages",
                    return_value={"opencv-python-headless": {"version": "5.0.0.93"}},
                ),
                mock.patch(
                    "tools.install.dependency_manager._ensure_pip_available",
                    return_value=0,
                ),
                mock.patch(
                    "tools.install.dependency_manager._preflight_pip",
                    return_value=0,
                ),
                mock.patch(
                    "tools.install.dependency_manager._install_with_pip",
                    return_value=0,
                ) as pip_install,
                mock.patch(
                    "tools.install.dependency_manager._update_homebrew_formula"
                ) as brew_update,
            ):
                result = install_dependencies(
                    CONTRACT_PATH,
                    receipt,
                    break_system_packages=False,
                )
        self.assertEqual(result, 0)
        self.assertEqual(
            tuple(pin.name for pin in pip_install.call_args.args[0]),
            ("opencv",),
        )
        brew_update.assert_not_called()

    def test_wrong_homebrew_dependency_updates_with_homebrew_not_pip(self) -> None:
        before = self._states(opencv_version="4.12.0")
        after = self._states()
        with tempfile.TemporaryDirectory() as temporary:
            receipt = Path(temporary) / "receipt.json"
            with (
                mock.patch(
                    "tools.install.dependency_manager.inspect_dependency_states",
                    side_effect=(before, after),
                ),
                mock.patch(
                    "tools.install.dependency_manager._homebrew_can_supply",
                    return_value=True,
                ),
                mock.patch(
                    "tools.install.dependency_manager._update_homebrew_formula"
                ) as brew_update,
                mock.patch(
                    "tools.install.dependency_manager._install_with_pip"
                ) as pip_install,
            ):
                result = install_dependencies(
                    CONTRACT_PATH,
                    receipt,
                    break_system_packages=False,
                )
        self.assertEqual(result, 0)
        brew_update.assert_called_once_with("opencv")
        pip_install.assert_not_called()

    def test_wrong_unknown_provider_stops_instead_of_layering_duplicate(self) -> None:
        states = self._states(
            opencv_version="4.12.0",
            opencv_provider="external",
        )
        with tempfile.TemporaryDirectory() as temporary:
            receipt = Path(temporary) / "receipt.json"
            with (
                mock.patch(
                    "tools.install.dependency_manager.inspect_dependency_states",
                    return_value=states,
                ),
                mock.patch(
                    "tools.install.dependency_manager._install_with_pip"
                ) as pip_install,
                mock.patch(
                    "tools.install.dependency_manager._update_homebrew_formula"
                ) as brew_update,
                self.assertRaisesRegex(RuntimeError, "unknown provider"),
            ):
                install_dependencies(
                    CONTRACT_PATH,
                    receipt,
                    break_system_packages=False,
                )
        pip_install.assert_not_called()
        brew_update.assert_not_called()
        self.assertFalse(receipt.exists())

    def test_ambiguous_pip_namespace_stops_before_install(self) -> None:
        contract = load_dependency_contract(CONTRACT_PATH)
        records = {
            pin.name: {
                "available": True,
                "module_version": pin.module_version,
                "module_origin": f"/user/site/{pin.module}/__init__.py",
                "import_error": None,
                "distributions": (
                    {
                        "opencv-python": {
                            "version": "5.0.0.93",
                            "root": "/user/site",
                        },
                        "opencv-python-headless": {
                            "version": "5.0.0.93",
                            "root": "/user/site",
                        },
                    }
                    if pin.name == "opencv"
                    else {}
                ),
            }
            for pin in contract.dependencies
        }
        with (
            mock.patch(
                "tools.install.dependency_manager._fresh_module_records",
                return_value=records,
            ),
            mock.patch(
                "tools.install.dependency_manager._homebrew_package_for_origin",
                return_value=None,
            ),
            self.assertRaisesRegex(RuntimeError, "ambiguous pip ownership"),
        ):
            from tools.install.dependency_manager import inspect_dependency_states

            inspect_dependency_states(contract)

    def test_equivalent_distribution_spellings_are_one_pip_owner(self) -> None:
        pillow = load_dependency_contract(CONTRACT_PATH).by_name()["pillow"]
        record = {
            "module_origin": "/user/site/PIL/__init__.py",
            "distributions": {
                "pillow": {
                    "version": pillow.pip_version,
                    "root": "/user/site",
                },
                "Pillow": {
                    "version": pillow.pip_version,
                    "root": "/user/site",
                },
            },
        }

        self.assertEqual(
            pip_package_for_record(pillow, record),
            ("Pillow", pillow.pip_version),
        )

    def test_uninstaller_never_removes_preexisting_or_changed_packages(self) -> None:
        receipt = (
            {
                "distribution": "numpy",
                "canonical_name": "numpy",
                "preexisting_version": "2.4.0",
                "installed_version": "2.5.2",
            },
            {
                "distribution": "imagecodecs",
                "canonical_name": "imagecodecs",
                "preexisting_version": None,
                "installed_version": "2026.8.16",
            },
            {
                "distribution": "Pillow",
                "canonical_name": "pillow",
                "preexisting_version": None,
                "installed_version": "12.3.0",
                "installation": {"origin": "PIL"},
            },
        )
        plan = build_uninstall_plan(
            receipt,
            {
                "numpy": {"version": "2.5.2"},
                "imagecodecs": {"version": "2027.1.1"},
                "pillow": {"version": "12.3.0", "installation": {"origin": "PIL"}},
            },
            {},
        )
        self.assertEqual(plan.removable, ("Pillow",))
        self.assertIn("numpy", {name.lower() for name in plan.preserved})
        self.assertIn("imagecodecs", plan.preserved)

    def test_external_dependency_preservation_propagates_to_its_dependencies(
        self,
    ) -> None:
        receipt = tuple(
            {
                "distribution": distribution,
                "canonical_name": canonical,
                "preexisting_version": None,
                "installed_version": version,
                "installation": {"origin": canonical},
            }
            for distribution, canonical, version in (
                ("numpy", "numpy", "2.5.2"),
                ("scipy", "scipy", "1.18.0"),
                ("imagecodecs", "imagecodecs", "2026.8.16"),
            )
        )
        plan = build_uninstall_plan(
            receipt,
            {p["canonical_name"]: {"version": p["installed_version"],
                                   "installation": p["installation"]} for p in receipt},
            {
                "scipy": {"another-photo-app"},
                "numpy": {"scipy", "imagecodecs"},
            },
        )
        self.assertEqual(plan.removable, ("imagecodecs",))
        self.assertIn("scipy", plan.preserved)
        self.assertIn("numpy", plan.preserved)


class UserInstallIdentityTest(unittest.TestCase):
    """Exercise the receipt and real metadata lookup without running pip."""
    name = "x5crop-fixture"
    module = "x5crop_fixture"

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.user_site = self.root / "user"
        self.user_site.mkdir()
        self.origin = self.user_site / f"{self.module}.py"
        self.info = self.user_site / f"{self.module}-1.dist-info"
        self.receipt = self.root / "receipt.json"
        self.version = None
        self.enterContext(mock.patch.object(sys, "path", [str(self.user_site), *sys.path]))
        self.enterContext(mock.patch.object(manager.site, "ENABLE_USER_SITE", True))
        self.site = self.enterContext(mock.patch.object(
            manager.site, "getusersitepackages", return_value=str(self.user_site)
        ))
        distributions = manager.metadata.distributions
        self.paths = [str(self.user_site)]
        self.enterContext(mock.patch.object(
            manager.metadata, "distributions",
            side_effect=lambda **kw: distributions(path=self.paths, **kw),
        ))
        self.enterContext(mock.patch.object(
            manager, "fresh_installed_packages", side_effect=self._fresh_packages
        ))
        self.enterContext(mock.patch.object(
            manager, "inspect_dependency_states", side_effect=self._states
        ))
        for fn in ("_ensure_pip_available", "_preflight_pip"):
            self.enterContext(mock.patch.object(manager, fn, return_value=0))
        self.pip_result = 0
        self.install = self.enterContext(mock.patch.object(
            manager, "_install_with_pip", side_effect=self._write_install
        ))
        self.command = self.enterContext(mock.patch.object(
            manager.subprocess, "run", return_value=mock.Mock(returncode=0)
        ))

    def _fresh_packages(self, selected):
        # Production starts a new interpreter after pip. This fixture stays
        # in one process, so its directory lookup must not reuse the preflight.
        importlib.invalidate_caches()
        return manager.installed_packages(selected)

    def _states(self, contract):
        pin, = contract.dependencies
        available = self.version is not None
        return (DependencyState(
            pin.name, pin.module, available, self.version,
            str(self.origin) if available else None,
            "pip" if available else "missing", self.name if available else None,
            self.version,
        ),)

    def _write_install(self, actions, **kwargs):
        self._write_files(actions[0].version)
        return self.pip_result

    def _write_files(self, version):
        self.version = version
        self.info.mkdir(exist_ok=True)
        self.origin.write_text(f"__version__ = '{version}'\n")
        (self.info / "METADATA").write_text(f"Name: {self.name}\nVersion: {version}\n")
        (self.info / "INSTALLER").write_text("pip\n")
        (self.info / "top_level.txt").write_text(f"{self.module}\n")
        (self.info / "RECORD").write_text(f"{self.origin.name},,\n{self.info.name}/RECORD,,\n")

    def _setup(self, version="1"):
        pin = manager.DependencyPin(self.name, self.module, version, self.name, version, None)
        with mock.patch.object(
            manager, "load_dependency_contract", return_value=manager.DependencyContract((pin,))
        ):
            return install_dependencies(CONTRACT_PATH, self.receipt, break_system_packages=False)

    def _preserved(self):
        self.assertEqual(uninstall_dependencies(self.receipt, no_relaunch=True), 0)
        self.command.assert_not_called()

    def test_own_package_can_be_reused_updated_and_removed(self):
        self.assertEqual(self._setup(), 0)
        self.assertEqual(self._setup(), 0)
        self.assertEqual(self._setup("2"), 0)
        self.assertEqual(self.install.call_count, 2)

        def remove(*args, **kwargs):
            self.paths.clear()
            return mock.Mock(returncode=0)

        self.command.side_effect = remove
        self.assertEqual(uninstall_dependencies(self.receipt, no_relaunch=True), 0)
        self.assertFalse(self.receipt.exists())
        self.command.assert_called_once_with(
            [sys.executable, "-m", "pip", "uninstall", "-y", self.name], check=False
        )

    def test_successful_pip_that_skips_removal_keeps_receipt(self):
        def install_in_same_clock_tick(*args, **kwargs):
            before = self.user_site.stat()
            result = self._write_install(*args, **kwargs)
            os.utime(self.user_site, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result

        self.install.side_effect = install_in_same_clock_tick
        self.assertEqual(self._setup(), 0)
        original = self.receipt.read_bytes()
        self.assertEqual(uninstall_dependencies(self.receipt, no_relaunch=True), 1)
        self.command.assert_called_once()
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_changed_user_site_stops_both_operations_and_keeps_receipt(self):
        self.assertEqual(self._setup(), 0)
        original = self.receipt.read_bytes()
        self.site.return_value = str(self.root / "another-user")
        with self.assertRaisesRegex(RuntimeError, "user site"):
            self._setup("2")
        with self.assertRaisesRegex(RuntimeError, "user site"):
            uninstall_dependencies(self.receipt, no_relaunch=True)
        self.assertEqual(self.receipt.read_bytes(), original)
        self.install.assert_called_once()
        self.command.assert_not_called()

    def test_user_package_updated_by_setup_is_not_owned(self):
        self._write_files("1")
        self.assertEqual(self._setup("2"), 0)
        self.assertEqual(self._setup("2"), 0)
        self._preserved()

    def test_external_upgrade_cannot_be_reclaimed_by_setup(self):
        self.assertEqual(self._setup(), 0)
        self._write_files("2")
        self.assertEqual(self._setup("3"), 0)
        self._preserved()

    def test_same_version_replacement_cannot_be_reclaimed_by_reuse(self):
        self.assertEqual(self._setup(), 0)
        self.origin.write_text("# externally replaced\n")
        self.assertEqual(self._setup(), 0)
        self._preserved()

    def test_same_version_in_another_root_is_preserved(self):
        self.assertEqual(self._setup(), 0)
        other = self.root / "external"
        self.user_site.rename(other)
        self.paths[:] = [str(other)]
        self._preserved()

    def test_installer_change_after_setup_is_preserved(self):
        self.assertEqual(self._setup(), 0)
        (self.info / "INSTALLER").write_text("brew\n")
        self._preserved()

    def test_competing_distribution_in_another_site_is_preserved(self):
        self.assertEqual(self._setup(), 0)
        other = self.root / "global"
        info = other / self.info.name
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Name: {self.name}\nVersion: 1\n")
        self.paths.append(str(other))
        self._preserved()

    def test_legacy_receipt_cannot_claim_current_distribution(self):
        self.assertEqual(self._setup(), 0)
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        receipt["schema"] = "x5crop_user_dependencies_v3"
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unsupported dependency receipt"):
            uninstall_dependencies(self.receipt, no_relaunch=True)
        self.command.assert_not_called()
        self.assertTrue(self.receipt.exists())

    def test_failed_install_cannot_be_claimed_by_subsequent_reuse(self):
        self.pip_result = 1
        self.assertEqual(self._setup(), 1)
        self.assertEqual(self._setup(), 0)
        self._preserved()

    def test_incomplete_or_duplicate_receipt_cannot_authorize_removal(self):
        self.assertEqual(self._setup(), 0)
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        package, = receipt["packages"]
        receipt["packages"].append(package)
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "receipt identity"):
            uninstall_dependencies(self.receipt, no_relaunch=True)
        receipt["packages"].pop()
        package.pop("installation")
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        self._preserved()


if __name__ == "__main__":
    unittest.main()
