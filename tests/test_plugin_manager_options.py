# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Automated unit tests for Plugin Options schema, validation, persistence, and dynamic Qt form.
"""

import os
from pathlib import Path
import tempfile
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide2 import QtCore, QtWidgets
    HAS_QT = True
except ImportError:
    try:
        from PyQt5 import QtCore, QtWidgets  # noqa: F401
        HAS_QT = True
    except ImportError:
        HAS_QT = False

from plugins.plugin_manager.core.config_store import PluginConfigStore
from plugins.plugin_manager.core.models import PluginHealthState
from plugins.plugin_manager.core.options import (
    OptionDefinition,
    OptionType,
    validate_and_coerce,
)
from plugins.plugin_manager.core.registry import PluginRegistry
from plugins.plugin_manager.core.scanner import PluginScanner
from plugins.plugin_manager.core.storage import LocalJsonStateAdapter, SettingsTomlStore

REPO_PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins"

if HAS_QT:
    from plugins.plugin_manager.gui.runner import get_or_create_app
    from plugins.plugin_manager.gui.widgets.settings_form import SettingsFormWidget
    from plugins.plugin_manager.gui.window import PluginManagerWindow


class TestPluginOptionsCore(unittest.TestCase):
    """Tests for OptionDefinition parsing, serialization, and validation."""

    def test_option_definition_from_dict(self):
        raw = {
            "type": "choice",
            "default": "dark",
            "description": "Theme choice",
            "choices": ["light", "dark"],
        }
        defn = OptionDefinition.from_dict("ui_theme", raw)
        self.assertEqual(defn.name, "ui_theme")
        self.assertEqual(defn.option_type, OptionType.CHOICE)
        self.assertEqual(defn.default, "dark")
        self.assertEqual(defn.choices, ["light", "dark"])

        data = defn.to_dict()
        self.assertEqual(data["name"], "ui_theme")
        self.assertEqual(data["type"], "choice")

    def test_validation_bool(self):
        defn = OptionDefinition("flag", OptionType.BOOL, default=False)
        valid, val, err = validate_and_coerce(defn, True)
        self.assertTrue(valid)
        self.assertTrue(val)

        valid, val, err = validate_and_coerce(defn, "yes")
        self.assertTrue(valid)
        self.assertTrue(val)

        valid, val, err = validate_and_coerce(defn, "invalid_val")
        self.assertFalse(valid)
        self.assertIsNotNone(err)

    def test_validation_int_and_float_bounds(self):
        defn_int = OptionDefinition("port", OptionType.INT, default=8000, min_value=1024, max_value=65535)
        self.assertTrue(validate_and_coerce(defn_int, 8080)[0])
        self.assertFalse(validate_and_coerce(defn_int, 80)[0])
        self.assertFalse(validate_and_coerce(defn_int, 70000)[0])
        self.assertFalse(validate_and_coerce(defn_int, "not_a_number")[0])

        defn_float = OptionDefinition("opacity", OptionType.FLOAT, default=1.0, min_value=0.0, max_value=1.0)
        self.assertTrue(validate_and_coerce(defn_float, 0.75)[0])
        self.assertFalse(validate_and_coerce(defn_float, 1.5)[0])

    def test_validation_choice(self):
        defn = OptionDefinition("theme", OptionType.CHOICE, default="classic", choices=["classic", "dark"])
        self.assertTrue(validate_and_coerce(defn, "dark")[0])
        self.assertFalse(validate_and_coerce(defn, "neon_cyberpunk")[0])


class TestPluginConfigStore(unittest.TestCase):
    """Tests for thread-safe config store persistence and schema defaults merging."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp_dir.name) / "configs.json"
        self.config_store = PluginConfigStore(file_path=self.store_path)
        self.definitions = {
            "theme": OptionDefinition("theme", OptionType.CHOICE, default="classic", choices=["classic", "dark"]),
            "opacity": OptionDefinition("opacity", OptionType.FLOAT, default=1.0, min_value=0.1, max_value=1.0),
            "enabled_feature": OptionDefinition("enabled_feature", OptionType.BOOL, default=True),
        }

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_get_defaults_when_empty(self):
        config = self.config_store.get_plugin_config("sample_plugin", self.definitions)
        self.assertEqual(config["theme"], "classic")
        self.assertEqual(config["opacity"], 1.0)
        self.assertTrue(config["enabled_feature"])

    def test_set_valid_config_and_persist(self):
        updated = self.config_store.set_plugin_config(
            "sample_plugin",
            {"theme": "dark", "opacity": 0.85},
            self.definitions,
        )
        self.assertEqual(updated["theme"], "dark")
        self.assertEqual(updated["opacity"], 0.85)
        self.assertTrue(updated["enabled_feature"])  # Default maintained

        # Verify disk reloading
        new_store = PluginConfigStore(file_path=self.store_path)
        reloaded = new_store.get_plugin_config("sample_plugin", self.definitions)
        self.assertEqual(reloaded["theme"], "dark")
        self.assertEqual(reloaded["opacity"], 0.85)

    def test_set_invalid_config_raises(self):
        with self.assertRaises(ValueError):
            self.config_store.set_plugin_config(
                "sample_plugin",
                {"opacity": 5.0},  # Exceeds max 1.0
                self.definitions,
            )

    def test_reset_plugin_config(self):
        self.config_store.set_plugin_config(
            "sample_plugin",
            {"theme": "dark"},
            self.definitions,
        )
        reset = self.config_store.reset_plugin_config("sample_plugin", self.definitions)
        self.assertEqual(reset["theme"], "classic")


class TestScannerOptionsParsing(unittest.TestCase):
    """Tests that filesystem scanner extracts options from metadata.toml."""

    def test_scanner_extracts_dynamic_cursor_options(self):
        scanner = PluginScanner(search_dirs=[REPO_PLUGINS_DIR])
        records = scanner.scan_all()
        self.assertIn("dynamic_cursor", records)

        dynamic_cursor = records["dynamic_cursor"]
        options = dynamic_cursor.metadata.options
        self.assertIn("pipe_name", options)
        self.assertIn("autostart_daemon", options)
        self.assertIn("enable_mic_tint", options)
        self.assertIn("listening_tint", options)

        self.assertEqual(options["pipe_name"].option_type, OptionType.STRING)
        self.assertEqual(options["autostart_daemon"].option_type, OptionType.BOOL)

    def test_all_repo_plugins_parse_non_empty_option_schemas(self):
        """Verifies all 4 repo plugins declare valid, non-empty [options.*] schemas."""
        scanner = PluginScanner(search_dirs=[REPO_PLUGINS_DIR])
        records = scanner.scan_all()

        expected_plugins = ("adce", "taskbar_hud", "plugin_manager", "dynamic_cursor")
        for plugin_name in expected_plugins:
            self.assertIn(plugin_name, records)
            rec = records[plugin_name]
            self.assertEqual(rec.health, PluginHealthState.READY)
            self.assertTrue(rec.metadata.options, f"{plugin_name} should declare options")

        # ADCE schema
        adce_opts = records["adce"].metadata.options
        self.assertEqual(
            set(adce_opts.keys()),
            {"host", "port", "autostart", "startup_command", "startup_cwd"},
        )
        self.assertEqual(adce_opts["host"].option_type, OptionType.STRING)
        self.assertEqual(adce_opts["host"].default, "127.0.0.1")
        self.assertEqual(adce_opts["port"].option_type, OptionType.INT)
        self.assertEqual(adce_opts["port"].default, 8424)
        self.assertEqual(adce_opts["port"].min_value, 1024)
        self.assertEqual(adce_opts["port"].max_value, 65535)
        self.assertEqual(adce_opts["autostart"].option_type, OptionType.BOOL)
        self.assertIs(adce_opts["autostart"].default, True)
        self.assertEqual(adce_opts["startup_command"].option_type, OptionType.STRING)
        self.assertEqual(adce_opts["startup_command"].default, "")
        self.assertEqual(adce_opts["startup_cwd"].option_type, OptionType.PATH)
        self.assertEqual(adce_opts["startup_cwd"].default, "")

        # Taskbar HUD schema
        hud_opts = records["taskbar_hud"].metadata.options
        self.assertEqual(set(hud_opts.keys()), {"pipe_name"})
        self.assertEqual(hud_opts["pipe_name"].option_type, OptionType.STRING)
        self.assertEqual(hud_opts["pipe_name"].default, "CasterTaskbarHud")

        # Plugin Manager schema
        pm_opts = records["plugin_manager"].metadata.options
        self.assertEqual(set(pm_opts.keys()), {"ipc_port"})
        self.assertEqual(pm_opts["ipc_port"].option_type, OptionType.INT)
        self.assertEqual(pm_opts["ipc_port"].default, 8344)
        self.assertEqual(pm_opts["ipc_port"].min_value, 1024)
        self.assertEqual(pm_opts["ipc_port"].max_value, 65535)

        # Dynamic Cursor schema
        dc_opts = records["dynamic_cursor"].metadata.options
        self.assertEqual(
            set(dc_opts.keys()),
            {
                "pipe_name",
                "autostart_daemon",
                "enable_mic_tint",
                "enable_context_badges",
                "listening_tint",
                "sleeping_tint",
                "muted_tint",
            },
        )


@unittest.skipUnless(HAS_QT, "Qt not available in environment")
class TestSettingsFormGui(unittest.TestCase):
    """Tests for dynamic SettingsFormWidget generation and window tabs."""

    @classmethod
    def setUpClass(cls):
        cls.app = get_or_create_app()

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp_dir.name) / "configs.json"
        self.config_store = PluginConfigStore(file_path=self.store_path)
        self.registry = PluginRegistry(
            search_dirs=[REPO_PLUGINS_DIR],
            storage=LocalJsonStateAdapter(file_path=Path(self.tmp_dir.name) / "states.json"),
            config_store=self.config_store,
        )

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_settings_form_generation_and_saving(self):
        form = SettingsFormWidget(config_store=self.config_store)
        records = self.registry.scan()
        cursor_rec = records.get("dynamic_cursor")
        self.assertIsNotNone(cursor_rec)

        form.set_plugin(cursor_rec)

        # Verify controls generated for all options
        self.assertIn("pipe_name", form._controls)
        self.assertIn("autostart_daemon", form._controls)
        self.assertIn("enable_mic_tint", form._controls)

        # Trigger save
        saved_events = []
        form.config_saved.connect(lambda name, cfg: saved_events.append((name, cfg)))
        form._on_save_clicked()

        self.assertEqual(len(saved_events), 1)
        self.assertEqual(saved_events[0][0], "dynamic_cursor")
        self.assertIn("pipe_name", saved_events[0][1])

    def test_settings_form_renders_editable_controls_for_all_repo_plugins(self):
        """Verifies SettingsFormWidget renders editable controls and hides empty state for all 4 plugins."""
        toml_path = Path(self.tmp_dir.name) / "settings.toml"
        toml_store = SettingsTomlStore(file_path=toml_path)
        registry = PluginRegistry(
            search_dirs=[REPO_PLUGINS_DIR],
            storage=toml_store,
            config_store=toml_store,
        )
        records = registry.scan()
        form = SettingsFormWidget(config_store=toml_store)

        for plugin_name in ("adce", "taskbar_hud", "plugin_manager", "dynamic_cursor"):
            rec = records[plugin_name]
            form.set_plugin(rec)

            self.assertTrue(
                form._empty_label.isHidden(),
                f"{plugin_name} should never display empty-options state",
            )
            self.assertFalse(form._scroll_area.isHidden())
            self.assertTrue(form._save_btn.isEnabled())
            self.assertTrue(form._reset_btn.isEnabled())
            self.assertEqual(set(form._controls.keys()), set(rec.metadata.options.keys()))

            for opt_name, (defn, widget) in form._controls.items():
                if defn.option_type == OptionType.BOOL:
                    self.assertIsInstance(widget, QtWidgets.QCheckBox)
                elif defn.option_type == OptionType.INT:
                    self.assertIsInstance(widget, QtWidgets.QSpinBox)
                    if defn.min_value is not None:
                        self.assertEqual(widget.minimum(), defn.min_value)
                    if defn.max_value is not None:
                        self.assertEqual(widget.maximum(), defn.max_value)
                elif defn.option_type == OptionType.PATH:
                    self.assertIsNotNone(widget.findChild(QtWidgets.QLineEdit))
                    self.assertIsNotNone(widget.findChild(QtWidgets.QPushButton))
                elif defn.option_type == OptionType.STRING:
                    self.assertIsInstance(widget, QtWidgets.QLineEdit)

    def test_all_repo_plugins_options_round_trip_through_settings_toml_store(self):
        """Verifies edited form options for all 4 plugins persist and reload cleanly via SettingsTomlStore."""
        toml_path = Path(self.tmp_dir.name) / "settings.toml"
        toml_store = SettingsTomlStore(file_path=toml_path)
        registry = PluginRegistry(
            search_dirs=[REPO_PLUGINS_DIR],
            storage=toml_store,
            config_store=toml_store,
        )
        records = registry.scan()
        form = SettingsFormWidget(config_store=toml_store)

        edited_payloads = {
            "adce": {
                "host": "127.0.0.2",
                "port": 9424,
                "autostart": False,
                "startup_command": "adce-daemon",
                "startup_cwd": "adce_workdir",
            },
            "taskbar_hud": {
                "pipe_name": "CustomTaskbarHudPipe",
            },
            "plugin_manager": {
                "ipc_port": 9344,
            },
            "dynamic_cursor": {
                "pipe_name": "custom_cursor_pipe",
                "autostart_daemon": False,
                "enable_mic_tint": False,
                "enable_context_badges": True,
                "listening_tint": "#00FF00",
                "sleeping_tint": "#FF0000",
                "muted_tint": "#444444",
            },
        }

        for plugin_name, edits in edited_payloads.items():
            rec = records[plugin_name]
            form.set_plugin(rec)

            for opt_name, new_val in edits.items():
                defn, control = form._controls[opt_name]
                form._set_control_value(defn, control, new_val)

            saved_events = []
            handler = lambda name, cfg: saved_events.append((name, cfg))  # noqa: E731
            form.config_saved.connect(handler)
            try:
                form._on_save_clicked()
            finally:
                form.config_saved.disconnect(handler)

            self.assertEqual(len(saved_events), 1)
            self.assertEqual(saved_events[0][0], plugin_name)
            self.assertEqual(saved_events[0][1], edits)

        # Reload from disk using a fresh SettingsTomlStore instance
        reloaded_store = SettingsTomlStore(file_path=toml_path)
        for plugin_name, expected in edited_payloads.items():
            rec = records[plugin_name]
            reloaded = reloaded_store.get_plugin_config(plugin_name, rec.metadata.options)
            self.assertEqual(reloaded, expected)

    def test_window_tab_switching_and_count(self):
        window = PluginManagerWindow(registry=self.registry)
        self.assertEqual(window._tabs.tabText(0), "Overview")

        # Select each item and verify Settings tab always displays non-zero option count
        for row in range(window._list_widget.count()):
            window._on_list_selection_changed(
                window._list_widget.item(row), None
            )
            tab_text = window._tabs.tabText(1)
            self.assertTrue(tab_text.startswith("Settings ("), f"Unexpected tab text: {tab_text}")


if __name__ == "__main__":
    unittest.main()
