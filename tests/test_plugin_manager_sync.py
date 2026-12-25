# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Unit tests for PluginSyncEngine cross-platform file synchronization.
"""

import os
from pathlib import Path
import tempfile
import unittest

from plugins.plugin_manager.core.sync import (
    PluginSyncEngine,
    is_dev_link,
    safe_remove_link_or_dir,
)


class TestPluginSyncEngine(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.source_dir = self.temp_path / "source_plugins"
        self.target_dir = self.temp_path / "target_plugins"

        self.source_dir.mkdir()
        self.target_dir.mkdir()

    def tearDown(self):
        # Safely unlink any dev junctions/symlinks before TemporaryDirectory cleanup on Python <3.12
        for base in (self.target_dir, self.source_dir, self.temp_path):
            if base.exists():
                for child in list(base.iterdir()):
                    if is_dev_link(child):
                        safe_remove_link_or_dir(child)
        self._temp_dir.cleanup()

    def test_discover_source_plugins(self):
        (self.source_dir / "plugin_a").mkdir()
        (self.source_dir / "plugin_a" / "metadata.toml").write_text('name = "plugin_a"\n', encoding="utf-8")

        (self.source_dir / "plugin_b").mkdir()
        (self.source_dir / "plugin_b" / "plugin.py").write_text('# plugin b\n', encoding="utf-8")

        (self.source_dir / ".hidden_folder").mkdir()
        (self.source_dir / "__pycache__").mkdir()

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)
        discovered = engine.discover_source_plugins()
        self.assertEqual(discovered, ["plugin_a", "plugin_b"])

    def test_drift_detection_and_sync(self):
        p_src = self.source_dir / "my_plugin"
        p_src.mkdir()
        (p_src / "metadata.toml").write_text('name = "my_plugin"\nversion = "1.0.0"\n', encoding="utf-8")
        (p_src / "plugin.py").write_text('print("v1")\n', encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)

        # 1. Target does not have the plugin
        drift = engine.get_plugin_drift("my_plugin")
        self.assertEqual(drift["status"], "missing_in_target")
        self.assertEqual(len(drift["added_files"]), 2)

        # 2. Sync to target
        res = engine.sync_plugin("my_plugin")
        self.assertEqual(len(res["copied"]), 2)
        self.assertEqual(res["deleted"], [])

        # 3. Target is now synced
        drift_after = engine.get_plugin_drift("my_plugin")
        self.assertEqual(drift_after["status"], "synced")
        self.assertEqual(len(drift_after["unchanged_files"]), 2)

        # 4. Modify source file
        (p_src / "plugin.py").write_text('print("v2 updated")\n', encoding="utf-8")
        drift_mod = engine.get_plugin_drift("my_plugin")
        self.assertEqual(drift_mod["status"], "drifted")
        self.assertIn("plugin.py", drift_mod["modified_files"])

        # 5. Add a stale file in target
        (self.target_dir / "my_plugin" / "old_stale.txt").write_text("obsolete", encoding="utf-8")
        drift_stale = engine.get_plugin_drift("my_plugin")
        self.assertIn("old_stale.txt", drift_stale["stale_files"])

        # 6. Re-sync with pruning
        res2 = engine.sync_plugin("my_plugin", prune_stale=True)
        self.assertIn("plugin.py", res2["copied"])
        self.assertIn("old_stale.txt", res2["deleted"])
        self.assertFalse((self.target_dir / "my_plugin" / "old_stale.txt").exists())

    def test_dry_run_does_not_modify_disk(self):
        p_src = self.source_dir / "plugin_c"
        p_src.mkdir()
        (p_src / "metadata.toml").write_text('name = "plugin_c"\n', encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)
        res = engine.sync_plugin("plugin_c", dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["copied"], ["metadata.toml"])
        self.assertFalse((self.target_dir / "plugin_c").exists())

    def test_resolve_local_source_dir_heuristics(self):
        """Verifies repository discovery heuristics across environment and settings."""
        import os
        custom_repo = self.temp_path / "custom_repo" / "plugins"
        custom_repo.mkdir(parents=True)

        # 1. Environment variable override
        old_env = os.environ.get("CASTER_PLUGINS_REPO")
        try:
            os.environ["CASTER_PLUGINS_REPO"] = str(custom_repo.parent)
            resolved = PluginSyncEngine.resolve_local_source_dir(target_dir=self.target_dir)
            self.assertEqual(resolved, custom_repo.resolve())
        finally:
            if old_env is not None:
                os.environ["CASTER_PLUGINS_REPO"] = old_env
            else:
                os.environ.pop("CASTER_PLUGINS_REPO", None)

        # 2. Target exclusion check (should not resolve to target_dir itself)
        try:
            os.environ["CASTER_PLUGINS_REPO"] = str(self.target_dir)
            resolved_target = PluginSyncEngine.resolve_local_source_dir(target_dir=self.target_dir)
            self.assertNotEqual(resolved_target, self.target_dir.resolve())
        finally:
            if old_env is not None:
                os.environ["CASTER_PLUGINS_REPO"] = old_env
            else:
                os.environ.pop("CASTER_PLUGINS_REPO", None)

    def test_discover_target_and_prune_orphaned_plugins(self):
        """Verifies detection and pruning of plugins present in target but absent from source."""
        # Source has plugin_live
        p_src = self.source_dir / "plugin_live"
        p_src.mkdir()
        (p_src / "metadata.toml").write_text('name = "plugin_live"\n', encoding="utf-8")

        # Target has plugin_live and orphaned plugin_dead
        p_dst_live = self.target_dir / "plugin_live"
        p_dst_live.mkdir()
        (p_dst_live / "metadata.toml").write_text('name = "plugin_live"\n', encoding="utf-8")

        p_dst_dead = self.target_dir / "plugin_dead"
        p_dst_dead.mkdir()
        (p_dst_dead / "metadata.toml").write_text('name = "plugin_dead"\n', encoding="utf-8")
        (p_dst_dead / "plugin.py").write_text('# dead\n', encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)

        target_plugins = engine.discover_target_plugins()
        self.assertEqual(sorted(target_plugins), ["plugin_dead", "plugin_live"])

        orphaned = engine.get_orphaned_plugins()
        self.assertEqual(orphaned, ["plugin_dead"])

        # Dry run
        dry_pruned = engine.prune_orphaned_plugins(dry_run=True)
        self.assertEqual(dry_pruned, ["plugin_dead"])
        self.assertTrue((self.target_dir / "plugin_dead").exists())

        # Actual prune
        pruned = engine.prune_orphaned_plugins(dry_run=False)
        self.assertEqual(pruned, ["plugin_dead"])
        self.assertFalse((self.target_dir / "plugin_dead").exists())
        self.assertTrue((self.target_dir / "plugin_live").exists())

    def test_stale_pyc_cleanup_removes_orphaned_bytecode_and_empty_pycache(self):
        """Verifies deleted .py files prune orphaned .pyc/.pyo files while keeping valid bytecode."""
        src_plugin = self.source_dir / "dynamic_cursor"
        src_plugin.mkdir()
        (src_plugin / "metadata.toml").write_text('name = "dynamic_cursor"\n', encoding="utf-8")
        (src_plugin / "plugin.py").write_text("# active plugin\n", encoding="utf-8")

        dst_plugin = self.target_dir / "dynamic_cursor"
        dst_plugin.mkdir()
        (dst_plugin / "metadata.toml").write_text('name = "dynamic_cursor"\n', encoding="utf-8")
        (dst_plugin / "plugin.py").write_text("# active plugin\n", encoding="utf-8")
        (dst_plugin / "printer_handler.py").write_text("# removed handler\n", encoding="utf-8")

        # Top-level __pycache__ with one valid .pyc and two stale bytecode files
        pycache = dst_plugin / "__pycache__"
        pycache.mkdir()
        (pycache / "plugin.cpython-310.pyc").write_bytes(b"valid pyc")
        (pycache / "printer_handler.cpython-310.pyc").write_bytes(b"stale pyc")
        (pycache / "printer_handler.cpython-310.opt-1.pyo").write_bytes(b"stale pyo")

        # Nested subpackage whose only module was removed, leaving only stale .pyc
        nested_sub = dst_plugin / "obsolete_sub"
        nested_pycache = nested_sub / "__pycache__"
        nested_pycache.mkdir(parents=True)
        (nested_pycache / "legacy_mod.cpython-310.pyc").write_bytes(b"nested stale pyc")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)

        # Dry run reports stale bytecode without touching disk
        dry_res = engine.sync_plugin("dynamic_cursor", dry_run=True, prune_stale=True)
        self.assertIn("printer_handler.py", dry_res["deleted"])
        self.assertEqual(
            dry_res["pruned_bytecode"],
            [
                "__pycache__/printer_handler.cpython-310.opt-1.pyo",
                "__pycache__/printer_handler.cpython-310.pyc",
                "obsolete_sub/__pycache__/legacy_mod.cpython-310.pyc",
            ],
        )
        self.assertTrue((pycache / "printer_handler.cpython-310.pyc").exists())

        # Actual sync removes stale .py, stale .pyc/.pyo, and empty nested __pycache__ + empty subdir
        res = engine.sync_plugin("dynamic_cursor", dry_run=False, prune_stale=True)
        self.assertIn("printer_handler.py", res["deleted"])
        self.assertEqual(
            res["pruned_bytecode"],
            [
                "__pycache__/printer_handler.cpython-310.opt-1.pyo",
                "__pycache__/printer_handler.cpython-310.pyc",
                "obsolete_sub/__pycache__/legacy_mod.cpython-310.pyc",
            ],
        )
        self.assertFalse((dst_plugin / "printer_handler.py").exists())
        self.assertFalse((pycache / "printer_handler.cpython-310.pyc").exists())
        self.assertFalse((pycache / "printer_handler.cpython-310.opt-1.pyo").exists())
        self.assertTrue((pycache / "plugin.cpython-310.pyc").exists())
        self.assertFalse(nested_pycache.exists())
        self.assertFalse(nested_sub.exists())

    def test_stale_pyc_cleanup_runs_even_when_sources_already_synced_and_removes_empty_pycache(self):
        """Verifies pre-existing orphaned .pyc files are cleaned even when .py sources have no drift."""
        src_plugin = self.source_dir / "clean_plugin"
        src_plugin.mkdir()
        (src_plugin / "plugin.py").write_text("# v1\n", encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)
        engine.sync_plugin("clean_plugin")

        # Plant a leftover stale .pyc in an otherwise synced plugin
        pycache = self.target_dir / "clean_plugin" / "__pycache__"
        pycache.mkdir()
        (pycache / "deleted_module.cpython-310.pyc").write_bytes(b"orphan")

        res = engine.sync_plugin("clean_plugin", dry_run=False, prune_stale=True)
        self.assertEqual(res["copied"], [])
        self.assertEqual(res["deleted"], [])
        self.assertEqual(res["pruned_bytecode"], ["__pycache__/deleted_module.cpython-310.pyc"])
        self.assertFalse(pycache.exists())

    def test_prune_orphans_preserves_common_dunder_and_non_dir_files_and_unlinks_junctions_safely(self):
        """Verifies orphan pruning preserves common/special entries and unlinks junctions without deleting targets."""
        # Valid source plugins: common + adce
        (self.source_dir / "common").mkdir()
        (self.source_dir / "common" / "__init__.py").write_text("", encoding="utf-8")
        (self.source_dir / "adce").mkdir()
        (self.source_dir / "adce" / "metadata.toml").write_text('name = "adce"\n', encoding="utf-8")

        # Target mirrors common + adce, plus special entries and two orphans (regular dir + junction)
        (self.target_dir / "common").mkdir()
        (self.target_dir / "common" / "__init__.py").write_text("", encoding="utf-8")
        (self.target_dir / "adce").mkdir()
        (self.target_dir / "adce" / "metadata.toml").write_text('name = "adce"\n', encoding="utf-8")
        (self.target_dir / "__pycache__").mkdir()
        (self.target_dir / "__pycache__" / "__init__.cpython-310.pyc").write_bytes(b"pkg")
        (self.target_dir / "__init__.py").write_text("# package marker\n", encoding="utf-8")
        (self.target_dir / "README.txt").write_text("user notes\n", encoding="utf-8")

        # Regular orphan directory
        orphan_dir = self.target_dir / "removed_plugin"
        orphan_dir.mkdir()
        (orphan_dir / "old.py").write_text("# old\n", encoding="utf-8")

        # External source directory linked as an orphaned dev junction
        external_repo_plugin = self.temp_path / "external_source_plugin"
        external_repo_plugin.mkdir()
        precious_file = external_repo_plugin / "precious_source.py"
        precious_file.write_text("# must survive unlinking!\n", encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)
        engine.link_plugin_dev(
            "external_source_plugin",
            source_dir=self.temp_path,
            target_dir=self.target_dir,
        )
        orphan_link = self.target_dir / "external_source_plugin"
        self.assertTrue(PluginSyncEngine.is_dev_link(orphan_link))

        # Prune via sync_all(prune_orphans=True)
        engine.sync_all(dry_run=False, prune_stale=True, prune_orphans=True)

        # Orphans removed
        self.assertFalse(os.path.lexists(orphan_dir))
        self.assertFalse(os.path.lexists(orphan_link))

        # External source repo files MUST remain completely intact
        self.assertTrue(external_repo_plugin.is_dir())
        self.assertTrue(precious_file.exists())
        self.assertEqual(precious_file.read_text(encoding="utf-8"), "# must survive unlinking!\n")

        # Valid plugins, common, dunder entries, and non-directory files MUST survive
        self.assertTrue((self.target_dir / "common" / "__init__.py").exists())
        self.assertTrue((self.target_dir / "adce" / "metadata.toml").exists())
        self.assertTrue((self.target_dir / "__pycache__" / "__init__.cpython-310.pyc").exists())
        self.assertTrue((self.target_dir / "__init__.py").exists())
        self.assertTrue((self.target_dir / "README.txt").exists())

    def test_dev_junction_create_detect_sync_skip_and_safe_unlink(self):
        """Verifies opt-in dev junction/symlink creation, detection, sync skip, and safe unlinking."""
        src_plugin = self.source_dir / "taskbar_hud"
        src_plugin.mkdir()
        src_meta = src_plugin / "metadata.toml"
        src_code = src_plugin / "plugin.py"
        src_meta.write_text('name = "taskbar_hud"\nversion = "1.1.0"\n', encoding="utf-8")
        src_code.write_text("# live source code\n", encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)

        # Start with a normal copied target directory
        engine.sync_plugin("taskbar_hud")
        dst_plugin = self.target_dir / "taskbar_hud"
        self.assertFalse(PluginSyncEngine.is_dev_link(dst_plugin))

        # Opt-in link replaces copy with a dev junction/symlink
        link_res = engine.link_plugin_dev("taskbar_hud")
        self.assertEqual(link_res["status"], "linked")
        self.assertTrue(PluginSyncEngine.is_dev_link(dst_plugin))
        self.assertTrue((dst_plugin / "plugin.py").exists())

        # Calling link_plugin_dev again is idempotent
        link_res2 = engine.link_plugin_dev("taskbar_hud")
        self.assertEqual(link_res2["status"], "already_linked")

        # Drift and sync_plugin detect the active dev link and skip destructive overwrite
        drift = engine.get_plugin_drift("taskbar_hud")
        self.assertEqual(drift["status"], "linked")
        self.assertTrue(drift["linked"])

        sync_res = engine.sync_plugin("taskbar_hud")
        self.assertTrue(sync_res["linked"])
        self.assertEqual(sync_res["copied"], [])
        self.assertEqual(sync_res["deleted"], [])
        self.assertEqual(sync_res["pruned_bytecode"], [])

        # Edits in source are immediately visible through the dev link
        src_code.write_text("# edited live\n", encoding="utf-8")
        self.assertEqual((dst_plugin / "plugin.py").read_text(encoding="utf-8"), "# edited live\n")

        # Safe unlink removes ONLY the link and leaves source directory completely intact
        unlinked = engine.unlink_plugin_dev("taskbar_hud")
        self.assertTrue(unlinked)
        self.assertFalse(os.path.lexists(dst_plugin))
        self.assertTrue(src_plugin.is_dir())
        self.assertTrue(src_meta.exists())
        self.assertEqual(src_code.read_text(encoding="utf-8"), "# edited live\n")

        # Unlinking again returns False
        self.assertFalse(engine.unlink_plugin_dev("taskbar_hud"))

    def test_link_all_dev_links_all_source_plugins_and_prunes_orphans(self):
        """Verifies link_all_dev links all source plugins and removes orphaned entries safely."""
        for name in ("adce", "common"):
            d = self.source_dir / name
            d.mkdir()
            (d / "__init__.py").write_text("", encoding="utf-8")

        orphan = self.target_dir / "old_plugin"
        orphan.mkdir()
        (orphan / "plugin.py").write_text("# old\n", encoding="utf-8")

        engine = PluginSyncEngine(source_dir=self.source_dir, target_dir=self.target_dir)
        results = engine.link_all_dev(prune_orphans=True)

        self.assertEqual(set(results.keys()), {"adce", "common"})
        self.assertTrue(PluginSyncEngine.is_dev_link(self.target_dir / "adce"))
        self.assertTrue(PluginSyncEngine.is_dev_link(self.target_dir / "common"))
        self.assertFalse(os.path.lexists(orphan))

        # Unlink both safely and verify source files remain intact
        for name in ("adce", "common"):
            self.assertTrue(engine.unlink_plugin_dev(name))
            self.assertTrue((self.source_dir / name / "__init__.py").exists())

    def test_broken_and_mismatched_junctions_and_paths_with_spaces(self):
        """Verifies broken orphan junctions, mismatched junctions, and paths with spaces work safely."""
        from plugins.plugin_manager.core.sync import _create_dev_link

        spaced_src = self.temp_path / "source with spaces" / "plugins"
        spaced_dst = self.temp_path / "target with spaces" / "plugins"
        spaced_src.mkdir(parents=True)
        spaced_dst.mkdir(parents=True)

        plugin_src = spaced_src / "my_plugin"
        plugin_src.mkdir()
        (plugin_src / "plugin.py").write_text("# canonical source\n", encoding="utf-8")

        # 1. Broken orphan junction in spaced_dst
        ephemeral = self.temp_path / "ephemeral_deleted"
        ephemeral.mkdir()
        broken_orphan = spaced_dst / "broken_orphan"
        _create_dev_link(broken_orphan, ephemeral)
        ephemeral.rmdir()
        self.assertTrue(PluginSyncEngine.is_dev_link(broken_orphan))

        # 2. Mismatched junction for my_plugin pointing to an unrelated directory
        other_dir = self.temp_path / "other_unrelated_dir"
        other_dir.mkdir()
        precious = other_dir / "keep_me.txt"
        precious.write_text("do not delete", encoding="utf-8")
        mismatched_link = spaced_dst / "my_plugin"
        _create_dev_link(mismatched_link, other_dir)

        try:
            engine = PluginSyncEngine(source_dir=spaced_src, target_dir=spaced_dst)
            pruned = engine.prune_orphaned_plugins(dry_run=False)
            self.assertEqual(pruned, ["broken_orphan"])
            self.assertFalse(os.path.lexists(broken_orphan))

            # Sync replaces mismatched junction without touching other_dir
            res = engine.sync_plugin("my_plugin", dry_run=False)
            self.assertFalse(res["linked"])
            self.assertEqual(res["copied"], ["plugin.py"])
            self.assertFalse(PluginSyncEngine.is_dev_link(mismatched_link))
            self.assertEqual((spaced_dst / "my_plugin" / "plugin.py").read_text(encoding="utf-8"), "# canonical source\n")
            self.assertTrue(precious.exists())
            self.assertEqual(precious.read_text(encoding="utf-8"), "do not delete")

            # Link with spaces in both source and target paths
            link_res = engine.link_plugin_dev("my_plugin")
            self.assertEqual(link_res["status"], "linked")
            self.assertTrue(PluginSyncEngine.is_dev_link(spaced_dst / "my_plugin"))
        finally:
            safe_remove_link_or_dir(spaced_dst / "my_plugin")
            safe_remove_link_or_dir(broken_orphan)


if __name__ == "__main__":
    unittest.main()
