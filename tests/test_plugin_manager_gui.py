# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Automated unit tests for Caster Plugin Manager GUI components.
Runs in offscreen Qt mode.
"""

import os
from pathlib import Path
import tempfile
import unittest

# Ensure Qt runs offscreen in headless test environments
os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide2 import QtCore, QtGui, QtWidgets
    from PySide2.QtTest import QTest
    HAS_QT = True
except ImportError:
    try:
        from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: F401
        from PyQt5.QtTest import QTest
        HAS_QT = True
    except ImportError:
        HAS_QT = False

if HAS_QT:
    from plugins.plugin_manager.core.models import (
        PluginHealthState,
        PluginMetadata,
        PluginRecord,
    )
    from plugins.plugin_manager.core.registry import PluginRegistry
    from plugins.plugin_manager.core.storage import LocalJsonStateAdapter
    from plugins.plugin_manager.gui.runner import get_or_create_app
    from plugins.plugin_manager.gui.widgets.detail_pane import DetailPane
    from plugins.plugin_manager.gui.widgets.plugin_row import PluginRowWidget
    from plugins.plugin_manager.gui.window import PluginManagerWindow


@unittest.skipUnless(HAS_QT, "Qt bindings (PySide2/PyQt5) not available in environment")
class TestPluginManagerGui(unittest.TestCase):
    """Headless Qt tests for Plugin Manager GUI widgets and windows."""

    @classmethod
    def setUpClass(cls):
        cls.app = get_or_create_app()

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp_dir.name) / "states.json"
        self.storage = LocalJsonStateAdapter(file_path=self.store_path)
        self.registry = PluginRegistry(storage=self.storage)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_plugin_row_widget_rendering(self):
        meta = PluginMetadata(
            name="test_hud",
            version="1.0.0",
            description="Test HUD Plugin",
            author="Developer",
        )
        rec = PluginRecord(metadata=meta, enabled=False, health=PluginHealthState.DISABLED)
        widget = PluginRowWidget(rec)

        self.assertEqual(widget._name_label.text(), "test_hud")
        self.assertEqual(widget._version_label.text(), "v1.0.0")
        self.assertEqual(widget._toggle_btn.text(), "Disabled")
        self.assertTrue(widget._toggle_btn.isEnabled())

        # Test toggle signal emission
        emitted = []
        widget.toggled.connect(lambda name, state: emitted.append((name, state)))
        widget._toggle_btn.click()

        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0], ("test_hud", True))

    def test_plugin_row_widget_unavailable_state(self):
        meta = PluginMetadata(name="broken_plugin", version="0.1.0", description="Broken")
        rec = PluginRecord(
            metadata=meta,
            enabled=False,
            health=PluginHealthState.MISSING_DEPENDENCIES,
            diagnostic_message="Missing lib",
        )
        widget = PluginRowWidget(rec)

        self.assertEqual(widget._toggle_btn.text(), "Unavailable")
        self.assertFalse(widget._toggle_btn.isEnabled())

    def test_detail_pane_population_and_clear(self):
        pane = DetailPane()
        meta = PluginMetadata(
            name="detail_test",
            version="2.0.0",
            description="Detailed test description",
            author="Author Name",
            platforms=["windows"],
            dependencies=["PySide2"],
            entry_point="plugin.py:Plugin",
            plugin_dir=Path(self.tmp_dir.name),
        )
        rec = PluginRecord(
            metadata=meta,
            enabled=True,
            health=PluginHealthState.READY,
            diagnostic_message="Sample diagnostic note",
        )

        pane.set_plugin(rec)
        self.assertEqual(pane._title_label.text(), "detail_test")
        self.assertIn("Author Name", pane._meta_subhead.text())
        self.assertEqual(pane._platforms_val.text(), "windows")
        self.assertEqual(pane._deps_val.text(), "PySide2")
        self.assertFalse(pane._diag_frame.isHidden())
        self.assertEqual(pane._diag_text.text(), "Sample diagnostic note")

        pane.clear()
        self.assertEqual(pane._title_label.text(), "Select a plugin")
        self.assertTrue(pane._diag_frame.isHidden())

    def test_window_list_population_and_filtering(self):
        window = PluginManagerWindow(registry=self.registry)

        # Asserts discovered repo plugins are listed
        list_widget = window._list_widget
        self.assertGreaterEqual(list_widget.count(), 4)

        # Test search filter
        window._search_input.setText("taskbar")
        self.assertEqual(list_widget.count(), 1)
        first_item = list_widget.item(0)
        self.assertEqual(first_item.data(QtCore.Qt.UserRole), "taskbar_hud")

        # Test detail pane updated on selection
        self.assertEqual(window._detail_pane._title_label.text(), "taskbar_hud")

        # Clear filter
        window._search_input.setText("")
        self.assertGreaterEqual(list_widget.count(), 4)

    def test_window_toggle_persists_state(self):
        window = PluginManagerWindow(registry=self.registry)

        # Trigger toggle on taskbar_hud
        window._on_plugin_toggled("taskbar_hud", True)

        # Check in memory and on disk
        rec = self.registry.get_plugin("taskbar_hud")
        self.assertIsNotNone(rec)
        self.assertTrue(rec.enabled)

        disk_state = self.storage.load_state()
        self.assertTrue(disk_state.get("taskbar_hud"))

        # Verify footer updated
        self.assertIn("Enabled: 1", window._footer_label.text())

    def test_window_keyboard_shortcuts(self):
        window = PluginManagerWindow(registry=self.registry)
        window.show()

        # Test Escape key closes window
        QTest.keyClick(window, QtCore.Qt.Key_Escape)
        self.assertFalse(window.isVisible())

    def test_window_runtime_ipc_wiring(self):
        """Verifies IPC running plugins update record.is_running and GUI indicators."""
        from unittest.mock import MagicMock
        mock_ipc = MagicMock()
        mock_ipc.is_connected.return_value = True
        mock_ipc.get_running_plugins.return_value = {"taskbar_hud"}

        window = PluginManagerWindow(registry=self.registry, ipc_client=mock_ipc)

        rec = window._all_records.get("taskbar_hud")
        self.assertIsNotNone(rec)
        self.assertTrue(rec.is_running)

        row_widget = window._row_widgets.get("taskbar_hud")
        self.assertIsNotNone(row_widget)
        self.assertEqual(row_widget._badge.text().strip(), "RUNNING")

        self.assertIn("Running: 1", window._footer_label.text())

    def test_window_config_saved_triggers_reload(self):
        """Verifies settings_form config_saved signal dispatches reload_plugin via IPC."""
        from unittest.mock import MagicMock
        mock_ipc = MagicMock()
        mock_ipc.is_connected.return_value = True
        mock_ipc.get_running_plugins.return_value = {"taskbar_hud"}
        mock_ipc.reload_plugin.return_value = (True, "Reloaded")

        window = PluginManagerWindow(registry=self.registry, ipc_client=mock_ipc)
        window._registry.set_enabled("taskbar_hud", True)
        window._all_records["taskbar_hud"].enabled = True

        window._settings_form.config_saved.emit("taskbar_hud", {"theme": "dark"})
        mock_ipc.reload_plugin.assert_called_once_with("taskbar_hud")

    def test_update_from_local_prunes_orphans_cleans_pyc_and_triggers_ipc_reload(self):
        """Verifies _on_update_from_local prunes orphans, cleans stale pyc, and reloads via IPC when connected."""
        from unittest.mock import MagicMock, patch

        src_dir = Path(self.tmp_dir.name) / "repo_plugins"
        dst_dir = Path(self.tmp_dir.name) / "user_plugins"
        src_dir.mkdir()
        dst_dir.mkdir()

        # Source plugin (updated)
        src_plugin = src_dir / "dynamic_cursor"
        src_plugin.mkdir()
        (src_plugin / "metadata.toml").write_text(
            'name = "dynamic_cursor"\nversion = "1.0.0"\ndescription = "Cursor"\n',
            encoding="utf-8",
        )
        (src_plugin / "plugin.py").write_text("# updated\n", encoding="utf-8")

        # Target has dynamic_cursor with stale printer_handler.py + stale .pyc, plus an orphan plugin
        dst_plugin = dst_dir / "dynamic_cursor"
        dst_plugin.mkdir()
        (dst_plugin / "metadata.toml").write_text(
            'name = "dynamic_cursor"\nversion = "1.0.0"\ndescription = "Cursor"\n',
            encoding="utf-8",
        )
        (dst_plugin / "plugin.py").write_text("# old\n", encoding="utf-8")
        (dst_plugin / "printer_handler.py").write_text("# stale\n", encoding="utf-8")
        pycache = dst_plugin / "__pycache__"
        pycache.mkdir()
        (pycache / "printer_handler.cpython-310.pyc").write_bytes(b"stale")
        (pycache / "plugin.cpython-310.pyc").write_bytes(b"valid")

        orphan_dir = dst_dir / "legacy_hud"
        orphan_dir.mkdir()
        (orphan_dir / "plugin.py").write_text("# orphan\n", encoding="utf-8")

        mock_ipc = MagicMock()
        mock_ipc.is_connected.return_value = True
        mock_ipc.get_running_plugins.return_value = {"dynamic_cursor"}
        mock_ipc.reload_all.return_value = (True, "Reloaded 1 plugin")

        registry = PluginRegistry(search_dirs=[dst_dir], storage=self.storage)
        window = PluginManagerWindow(registry=registry, ipc_client=mock_ipc)

        with patch(
            "plugins.plugin_manager.core.sync.resolve_default_target_dir",
            return_value=dst_dir,
        ), patch.object(
            window, "_resolve_local_source_dir", return_value=src_dir
        ), patch.object(
            QtWidgets.QMessageBox, "information"
        ) as mock_info:
            window._on_update_from_local()

        self.assertFalse(orphan_dir.exists())
        self.assertFalse((dst_plugin / "printer_handler.py").exists())
        self.assertFalse((pycache / "printer_handler.cpython-310.pyc").exists())
        self.assertTrue((pycache / "plugin.cpython-310.pyc").exists())

        mock_ipc.reload_all.assert_called_once()
        mock_info.assert_called_once()
        info_text = mock_info.call_args[0][2]
        self.assertIn("legacy_hud", info_text)
        self.assertIn("Pruned stale bytecode: 1", info_text)
        self.assertIn("Live Caster reload: Succeeded", info_text)
        self.assertIn("dynamic_cursor", window._all_records)
        self.assertNotIn("legacy_hud", window._all_records)

    def test_update_from_local_offline_skips_ipc_reload_without_crashing(self):
        """Verifies _on_update_from_local completes sync and orphan pruning cleanly when IPC is offline."""
        from unittest.mock import MagicMock, patch

        src_dir = Path(self.tmp_dir.name) / "repo_plugins_off"
        dst_dir = Path(self.tmp_dir.name) / "user_plugins_off"
        src_dir.mkdir()
        dst_dir.mkdir()

        src_plugin = src_dir / "adce"
        src_plugin.mkdir()
        (src_plugin / "metadata.toml").write_text(
            'name = "adce"\nversion = "1.0.0"\ndescription = "ADCE"\n',
            encoding="utf-8",
        )
        (src_plugin / "plugin.py").write_text("# adce\n", encoding="utf-8")

        orphan_dir = dst_dir / "obsolete_plugin"
        orphan_dir.mkdir()
        (orphan_dir / "metadata.toml").write_text('name = "obsolete_plugin"\n', encoding="utf-8")

        mock_ipc = MagicMock()
        mock_ipc.is_connected.return_value = False

        registry = PluginRegistry(search_dirs=[dst_dir], storage=self.storage)
        window = PluginManagerWindow(registry=registry, ipc_client=mock_ipc)

        with patch(
            "plugins.plugin_manager.core.sync.resolve_default_target_dir",
            return_value=dst_dir,
        ), patch.object(
            window, "_resolve_local_source_dir", return_value=src_dir
        ), patch.object(
            QtWidgets.QMessageBox, "information"
        ) as mock_info:
            window._on_update_from_local()

        self.assertTrue((dst_dir / "adce" / "plugin.py").exists())
        self.assertFalse(orphan_dir.exists())
        mock_ipc.reload_all.assert_not_called()
        mock_info.assert_called_once()
        info_text = mock_info.call_args[0][2]
        self.assertIn("Live Caster reload: Skipped", info_text)

    def test_update_from_local_handles_ipc_reload_failure_gracefully(self):
        """Verifies _on_update_from_local reports IPC reload errors without failing the sync."""
        from unittest.mock import MagicMock, patch

        src_dir = Path(self.tmp_dir.name) / "repo_plugins_err"
        dst_dir = Path(self.tmp_dir.name) / "user_plugins_err"
        src_dir.mkdir()
        dst_dir.mkdir()

        src_plugin = src_dir / "taskbar_hud"
        src_plugin.mkdir()
        (src_plugin / "metadata.toml").write_text(
            'name = "taskbar_hud"\nversion = "1.1.0"\ndescription = "HUD"\n',
            encoding="utf-8",
        )

        mock_ipc = MagicMock()
        mock_ipc.is_connected.return_value = True
        mock_ipc.get_running_plugins.return_value = set()
        mock_ipc.reload_all.return_value = (False, "Engine busy")

        registry = PluginRegistry(search_dirs=[dst_dir], storage=self.storage)
        window = PluginManagerWindow(registry=registry, ipc_client=mock_ipc)

        with patch(
            "plugins.plugin_manager.core.sync.resolve_default_target_dir",
            return_value=dst_dir,
        ), patch.object(
            window, "_resolve_local_source_dir", return_value=src_dir
        ), patch.object(
            QtWidgets.QMessageBox, "information"
        ) as mock_info:
            window._on_update_from_local()

        mock_ipc.reload_all.assert_called_once()
        mock_info.assert_called_once()
        info_text = mock_info.call_args[0][2]
        self.assertIn("Live Caster reload: Failed (Engine busy)", info_text)


if __name__ == "__main__":
    unittest.main()
