# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Unit and integration test suite for Caster Plugin Manager core headless engine.
"""

from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import threading
import unittest

from plugins.plugin_manager.core.models import (
    PluginHealthState,
    PluginMetadata,
    PluginRecord,
)
from plugins.plugin_manager.core.registry import PluginRegistry
from plugins.plugin_manager.core.scanner import PluginScanner, parse_toml_bytes
from plugins.plugin_manager.core.storage import LocalJsonStateAdapter
from plugins.plugin_manager.core.validator import PluginValidator


class TestPluginManagerModels(unittest.TestCase):
    """Tests for PluginMetadata and PluginRecord data structures."""

    def test_metadata_immutability(self):
        meta = PluginMetadata(
            name="test_plugin",
            version="1.0.0",
            description="Test Description",
            author="Author",
        )
        self.assertEqual(meta.name, "test_plugin")
        self.assertEqual(meta.version, "1.0.0")

        with self.assertRaises(FrozenInstanceError):
            meta.name = "mutated"  # type: ignore[misc]

    def test_record_serialization(self):
        meta = PluginMetadata(
            name="demo_plugin",
            version="2.1.0",
            description="Demo Description",
            author="Test Author",
            dependencies=["pytest"],
            platforms=["windows", "linux"],
        )
        record = PluginRecord(
            metadata=meta,
            enabled=True,
            health=PluginHealthState.READY,
        )
        data = record.to_dict()
        self.assertEqual(data["name"], "demo_plugin")
        self.assertEqual(data["version"], "2.1.0")
        self.assertTrue(data["enabled"])
        self.assertEqual(data["health"], "ready")
        self.assertEqual(data["dependencies"], ["pytest"])
        self.assertEqual(data["platforms"], ["windows", "linux"])


class TestPluginScanner(unittest.TestCase):
    """Tests for filesystem scanning and TOML parsing with fault containment."""

    def test_parse_toml_bytes(self):
        content = b"""
name = "sample"
version = "1.2.3"
description = "A sample plugin"
dependencies = ["PySide2", "requests"]
platforms = ["windows"]
"""
        parsed = parse_toml_bytes(content)
        self.assertEqual(parsed["name"], "sample")
        self.assertEqual(parsed["version"], "1.2.3")
        self.assertEqual(parsed["dependencies"], ["PySide2", "requests"])
        self.assertEqual(parsed["platforms"], ["windows"])

    def test_scan_existing_repository_plugins(self):
        scanner = PluginScanner()
        records = scanner.scan_all()

        self.assertIn("adce", records)
        self.assertIn("taskbar_hud", records)
        self.assertIn("dynamic_cursor", records)
        self.assertIn("plugin_manager", records)

        taskbar_hud = records["taskbar_hud"]
        self.assertEqual(taskbar_hud.metadata.name, "taskbar_hud")
        self.assertEqual(taskbar_hud.metadata.platforms, ["windows"])

    def test_scanner_malformed_metadata_containment(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)

            # 1. Healthy plugin
            valid_dir = base / "valid_plugin"
            valid_dir.mkdir()
            (valid_dir / "metadata.toml").write_text(
                'name = "valid_plugin"\nversion = "1.0.0"\ndescription = "Valid"\n',
                encoding="utf-8",
            )

            # 2. Corrupted TOML plugin
            invalid_dir = base / "broken_plugin"
            invalid_dir.mkdir()
            (invalid_dir / "metadata.toml").write_text(
                'name = "broken\nversion = [unclosed syntax',
                encoding="utf-8",
            )

            scanner = PluginScanner(search_dirs=[base])
            records = scanner.scan_all()

            # Scanner should discover both without raising
            self.assertIn("valid_plugin", records)
            self.assertIn("broken_plugin", records)

            self.assertEqual(records["valid_plugin"].health, PluginHealthState.READY)
            self.assertEqual(records["broken_plugin"].health, PluginHealthState.MALFORMED_METADATA)
            self.assertIsNotNone(records["broken_plugin"].diagnostic_message)

    def test_multi_directory_scan_precedence(self):
        """Verifies earlier search directories take precedence over later directories."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            user_dir = base / "user_content" / "plugins"
            repo_dir = base / "repo" / "plugins"

            user_plugin = user_dir / "custom_plugin"
            repo_plugin = repo_dir / "custom_plugin"
            repo_other = repo_dir / "repo_only_plugin"

            user_plugin.mkdir(parents=True)
            repo_plugin.mkdir(parents=True)
            repo_other.mkdir(parents=True)

            (user_plugin / "metadata.toml").write_text(
                'name = "custom_plugin"\nversion = "2.0.0-user"\ndescription = "User override"\n',
                encoding="utf-8",
            )
            (repo_plugin / "metadata.toml").write_text(
                'name = "custom_plugin"\nversion = "1.0.0-repo"\ndescription = "Repo base"\n',
                encoding="utf-8",
            )
            (repo_other / "metadata.toml").write_text(
                'name = "repo_only_plugin"\nversion = "1.0.0"\ndescription = "Repo only"\n',
                encoding="utf-8",
            )

            scanner = PluginScanner(search_dirs=[user_dir, repo_dir])
            records = scanner.scan_all()

            self.assertIn("custom_plugin", records)
            self.assertIn("repo_only_plugin", records)
            self.assertEqual(records["custom_plugin"].metadata.version, "2.0.0-user")
            self.assertEqual(records["custom_plugin"].metadata.description, "User override")
            self.assertEqual(records["repo_only_plugin"].metadata.version, "1.0.0")

    def test_scanner_manifest_resolver_integration(self):
        """Verifies PluginScanner resolves plugin records using connected ManifestResolver."""
        import json
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            plugin_dir = base / "manifest_backed_plugin"
            plugin_dir.mkdir()

            manifest_file = base / "manifest.json"
            manifest_payload = {
                "version": 1,
                "plugins": {
                    "manifest_backed_plugin": {
                        "version": "1.5.0",
                        "description": "Discovered via ManifestResolver",
                        "author": "Manifest Author",
                    }
                },
            }
            manifest_file.write_text(json.dumps(manifest_payload), encoding="utf-8")

            scanner = PluginScanner(search_dirs=[base], manifest_path=manifest_file)
            records = scanner.scan_all()

            self.assertIn("manifest_backed_plugin", records)
            rec = records["manifest_backed_plugin"]
            self.assertEqual(rec.metadata.version, "1.5.0")
            self.assertEqual(rec.metadata.description, "Discovered via ManifestResolver")
            self.assertEqual(rec.metadata.author, "Manifest Author")

    def test_scanner_handles_valid_broken_and_circular_dev_links(self):
        """Verifies PluginScanner traverses valid junctions and safely skips broken/circular links."""
        from plugins.plugin_manager.core.sync import (
            PluginSyncEngine,
            _create_dev_link,
            safe_remove_link_or_dir,
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src_root = base / "src_plugins"
            dst_root = base / "dst_plugins"
            src_root.mkdir()
            dst_root.mkdir()

            # 1. Valid linked plugin
            valid_src = src_root / "linked_plugin"
            valid_src.mkdir()
            (valid_src / "metadata.toml").write_text(
                'name = "linked_plugin"\nversion = "1.2.0"\ndescription = "Linked"\n',
                encoding="utf-8",
            )
            engine = PluginSyncEngine(source_dir=src_root, target_dir=dst_root)
            engine.link_plugin_dev("linked_plugin")

            # 2. Broken link (target deleted after link creation)
            ephemeral_target = base / "deleted_target"
            ephemeral_target.mkdir()
            broken_link = dst_root / "broken_plugin"
            _create_dev_link(broken_link, ephemeral_target)
            ephemeral_target.rmdir()

            # 3. Circular link pointing back to dst_root itself
            circular_link = dst_root / "loop_plugin"
            _create_dev_link(circular_link, dst_root)

            try:
                scanner = PluginScanner(search_dirs=[dst_root])
                records = scanner.scan_all()

                self.assertIn("linked_plugin", records)
                self.assertEqual(records["linked_plugin"].metadata.version, "1.2.0")
                self.assertEqual(records["linked_plugin"].health, PluginHealthState.READY)
                self.assertNotIn("broken_plugin", records)
                self.assertNotIn("loop_plugin", records)
            finally:
                safe_remove_link_or_dir(dst_root / "linked_plugin")
                safe_remove_link_or_dir(broken_link)
                safe_remove_link_or_dir(circular_link)


class TestPluginValidator(unittest.TestCase):
    """Tests for platform compatibility and dependency checking."""

    def test_platform_supported(self):
        validator = PluginValidator(target_platform="windows")

        win_meta = PluginMetadata(
            name="win_only",
            version="1.0.0",
            description="",
            platforms=["windows"],
        )
        self.assertTrue(validator.is_platform_supported(win_meta))

        linux_meta = PluginMetadata(
            name="linux_only",
            version="1.0.0",
            description="",
            platforms=["linux"],
        )
        self.assertFalse(validator.is_platform_supported(linux_meta))

    def test_dependency_checking(self):
        validator = PluginValidator()
        self.assertTrue(validator.check_dependency("pytest"))
        self.assertFalse(validator.check_dependency("non_existent_fake_package_12345"))

    def test_validate_record_lifecycle(self):
        validator = PluginValidator(target_platform="windows")

        # Incompatible platform
        meta_incompatible = PluginMetadata(
            name="linux_app",
            version="1.0.0",
            description="",
            platforms=["linux"],
        )
        rec = PluginRecord(metadata=meta_incompatible, enabled=True)
        validator.validate_record(rec)
        self.assertEqual(rec.health, PluginHealthState.INCOMPATIBLE_PLATFORM)

        # Missing dependency
        meta_missing_dep = PluginMetadata(
            name="dep_app",
            version="1.0.0",
            description="",
            platforms=["windows"],
            dependencies=["fake_lib_xyz"],
        )
        rec2 = PluginRecord(metadata=meta_missing_dep, enabled=True)
        validator.validate_record(rec2)
        self.assertEqual(rec2.health, PluginHealthState.MISSING_DEPENDENCIES)
        self.assertIn("fake_lib_xyz", rec2.missing_dependencies)

        # Healthy disabled vs enabled
        meta_ok = PluginMetadata(
            name="ok_app",
            version="1.0.0",
            description="",
            platforms=["windows"],
            dependencies=["pytest"],
        )
        rec3 = PluginRecord(metadata=meta_ok, enabled=False)
        validator.validate_record(rec3)
        self.assertEqual(rec3.health, PluginHealthState.DISABLED)

        rec3.enabled = True
        validator.validate_record(rec3)
        self.assertEqual(rec3.health, PluginHealthState.READY)


class TestLocalStorageAdapter(unittest.TestCase):
    """Tests for thread-safe atomic file storage adapter."""

    def test_atomic_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_path = Path(tmp_dir) / "sub" / "plugin_states.json"
            adapter = LocalJsonStateAdapter(file_path=store_path)

            self.assertEqual(adapter.load_state(), {})

            test_state = {"taskbar_hud": True, "adce": False}
            adapter.save_state(test_state)

            loaded = adapter.load_state()
            self.assertEqual(loaded, test_state)
            self.assertTrue(store_path.exists())

    def test_corrupted_file_recovery(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_path = Path(tmp_dir) / "corrupt.json"
            store_path.write_text("{invalid json format: ", encoding="utf-8")

            adapter = LocalJsonStateAdapter(file_path=store_path)
            self.assertEqual(adapter.load_state(), {})


class TestPluginRegistryController(unittest.TestCase):
    """Tests for unified PluginRegistry controller API."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp_dir.name) / "states.json"
        self.storage = LocalJsonStateAdapter(file_path=self.store_path)
        self.registry = PluginRegistry(storage=self.storage)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_scan_and_get_plugin(self):
        plugins = self.registry.scan()
        self.assertIn("taskbar_hud", plugins)

        record = self.registry.get_plugin("taskbar_hud")
        self.assertIsNotNone(record)
        self.assertEqual(record.metadata.name, "taskbar_hud")

    def test_set_enabled_and_persist(self):
        self.registry.scan()
        record = self.registry.set_enabled("taskbar_hud", True)
        self.assertTrue(record.enabled)

        # Verify persisted on disk
        stored = self.storage.load_state()
        self.assertTrue(stored.get("taskbar_hud"))

        # Verify new registry instance reloads state
        new_reg = PluginRegistry(storage=self.storage)
        reloaded_record = new_reg.get_plugin("taskbar_hud")
        self.assertIsNotNone(reloaded_record)
        self.assertTrue(reloaded_record.enabled)

    def test_set_enabled_non_existent_raises(self):
        with self.assertRaises(KeyError):
            self.registry.set_enabled("non_existent_plugin_name", True)

    def test_export_records(self):
        exported = self.registry.export_records()
        self.assertIsInstance(exported, list)
        self.assertGreater(len(exported), 0)
        names = [entry["name"] for entry in exported]
        self.assertIn("adce", names)
        self.assertIn("taskbar_hud", names)

    def test_thread_safe_concurrent_toggles(self):
        self.registry.scan()
        errors = []

        def worker(plugin_name: str, state: bool):
            try:
                for _ in range(10):
                    self.registry.set_enabled(plugin_name, state)
            except Exception as ex:
                errors.append(ex)

        threads = []
        for i in range(10):
            t1 = threading.Thread(target=worker, args=("taskbar_hud", i % 2 == 0))
            t2 = threading.Thread(target=worker, args=("adce", i % 2 != 0))
            threads.extend([t1, t2])

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        self.assertTrue(self.store_path.exists())


if __name__ == "__main__":
    unittest.main()
