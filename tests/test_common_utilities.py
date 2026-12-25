# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Unit tests for shared path resolution, atomic file writes, Qt compatibility shim,
and printer handler teardown utilities.
"""

import builtins
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import plugins.common as common_pkg
from plugins.common.paths import (
    atomic_write_text,
    resolve_data_dir,
    resolve_plugins_dir,
    resolve_rules_config_path,
    resolve_settings_path,
    resolve_user_dir,
)
from plugins.common.plugin_base import unregister_printer_handler


class TestCommonExports(unittest.TestCase):
    """Verifies common package public re-exports."""

    def test_common_package_exports_paths_and_printer_helpers(self):
        for symbol in (
            "resolve_user_dir",
            "resolve_plugins_dir",
            "resolve_settings_path",
            "resolve_rules_config_path",
            "resolve_data_dir",
            "atomic_write_text",
            "unregister_printer_handler",
        ):
            self.assertTrue(hasattr(common_pkg, symbol), f"Missing export: {symbol}")
            self.assertIn(symbol, common_pkg.__all__)


class TestPathResolution(unittest.TestCase):
    """Verifies canonical Caster path resolution precedence and fallbacks."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_caster_settings(self, user_dir=None, rules_path=None, settings_file=None):
        caster_pkg = types.ModuleType("castervoice")
        lib_pkg = types.ModuleType("castervoice.lib")
        settings_mod = types.ModuleType("castervoice.lib.settings")
        paths_dict = {}
        if user_dir is not None:
            paths_dict["USER_DIR"] = str(user_dir)
        if rules_path is not None:
            paths_dict["RULES_CONFIG_PATH"] = str(rules_path)
        settings_mod.SETTINGS = {"paths": paths_dict} if paths_dict else None
        settings_mod.get_filename = lambda: str(settings_file) if settings_file is not None else None
        caster_pkg.lib = lib_pkg
        lib_pkg.settings = settings_mod
        return {
            "castervoice": caster_pkg,
            "castervoice.lib": lib_pkg,
            "castervoice.lib.settings": settings_mod,
        }

    def test_resolve_user_dir_prefers_caster_settings(self):
        configured = self.base / "from_settings"
        env_dir = self.base / "from_env"
        fake_mods = self._fake_caster_settings(user_dir=configured)
        with patch.dict(sys.modules, fake_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(env_dir)}, clear=False
        ):
            self.assertEqual(resolve_user_dir(), configured.resolve())

    def test_resolve_user_dir_env_then_localappdata_then_home(self):
        env_dir = self.base / "env_user"
        appdata_dir = self.base / "local_appdata"
        home_dir = self.base / "fake_home"
        fake_mods = self._fake_caster_settings()

        with patch.dict(sys.modules, fake_mods), patch.object(Path, "home", return_value=home_dir):
            with patch.dict(
                os.environ,
                {"CASTER_USER_DIR": str(env_dir), "LOCALAPPDATA": str(appdata_dir)},
                clear=False,
            ):
                self.assertEqual(resolve_user_dir(), env_dir.resolve())

            with patch.dict(
                os.environ,
                {"CASTER_USER_DIR": "", "LOCALAPPDATA": str(appdata_dir)},
                clear=False,
            ):
                self.assertEqual(resolve_user_dir(), (appdata_dir / "caster").resolve())

            with patch.dict(
                os.environ,
                {"CASTER_USER_DIR": "", "LOCALAPPDATA": ""},
                clear=False,
            ):
                self.assertEqual(resolve_user_dir(), (home_dir / ".caster").resolve())

    def test_resolve_plugins_and_data_dirs(self):
        custom_user = self.base / "custom_user"
        fake_mods = self._fake_caster_settings()
        with patch.dict(sys.modules, fake_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(custom_user)}, clear=False
        ):
            self.assertEqual(
                resolve_plugins_dir(),
                custom_user.resolve() / "caster_user_content" / "plugins",
            )
            self.assertEqual(resolve_data_dir(), custom_user.resolve() / "data")

        explicit_user = self.base / "explicit_user"
        self.assertEqual(
            resolve_plugins_dir(explicit_user),
            explicit_user.resolve() / "caster_user_content" / "plugins",
        )
        self.assertEqual(resolve_data_dir(explicit_user), explicit_user.resolve() / "data")

    def test_resolve_settings_path_precedence(self):
        explicit = self.base / "explicit.toml"
        from_caster = self.base / "caster_runtime" / "settings.toml"
        env_user = self.base / "env_user"

        self.assertEqual(resolve_settings_path(explicit), explicit.resolve())

        fake_mods = self._fake_caster_settings(settings_file=from_caster)
        with patch.dict(sys.modules, fake_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(env_user)}, clear=False
        ):
            self.assertEqual(resolve_settings_path(), from_caster.resolve())

        empty_mods = self._fake_caster_settings()
        with patch.dict(sys.modules, empty_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(env_user)}, clear=False
        ):
            self.assertEqual(
                resolve_settings_path(),
                env_user.resolve() / "settings" / "settings.toml",
            )

    def test_resolve_rules_config_path_precedence(self):
        from_caster = self.base / "custom_rules" / "rules.toml"
        env_user = self.base / "env_user"
        explicit_user = self.base / "explicit_user"

        fake_mods = self._fake_caster_settings(rules_path=from_caster)
        with patch.dict(sys.modules, fake_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(env_user)}, clear=False
        ):
            self.assertEqual(resolve_rules_config_path(), from_caster.resolve())
            self.assertEqual(
                resolve_rules_config_path(explicit_user),
                explicit_user.resolve() / "settings" / "rules.toml",
            )

        empty_mods = self._fake_caster_settings()
        with patch.dict(sys.modules, empty_mods), patch.dict(
            os.environ, {"CASTER_USER_DIR": str(env_user)}, clear=False
        ):
            self.assertEqual(
                resolve_rules_config_path(),
                env_user.resolve() / "settings" / "rules.toml",
            )


class TestAtomicWriteText(unittest.TestCase):
    """Verifies atomic text persistence and failure cleanup."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_atomic_write_creates_dirs_and_overwrites_safely(self):
        target = self.base / "nested" / "config.toml"
        with patch("plugins.common.paths.os.fsync", wraps=os.fsync) as mock_fsync:
            result = atomic_write_text(target, 'title = "alpha"\n')
            self.assertEqual(result, target.resolve())
            mock_fsync.assert_called_once()

        self.assertEqual(target.read_text(encoding="utf-8"), 'title = "alpha"\n')

        atomic_write_text(target, 'title = "beta"\n')
        self.assertEqual(target.read_text(encoding="utf-8"), 'title = "beta"\n')

        # Ensure no leftover temp files remain in target directory
        leftovers = [p.name for p in target.parent.iterdir() if p.suffix == ".tmp"]
        self.assertEqual(leftovers, [])

    def test_atomic_write_cleans_up_temp_file_on_replace_failure(self):
        target = self.base / "settings.toml"
        target.write_text("original = true\n", encoding="utf-8")

        with patch("plugins.common.paths.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                atomic_write_text(target, "corrupted = true\n")

        self.assertEqual(target.read_text(encoding="utf-8"), "original = true\n")
        leftovers = [p.name for p in target.parent.iterdir() if p.suffix == ".tmp"]
        self.assertEqual(leftovers, [])


class TestQtCompat(unittest.TestCase):
    """Verifies Qt compatibility import fallback order."""

    def _load_qt_compat_isolated(self, available_modules, blocked_prefixes):
        module_path = (
            Path(__file__).resolve().parents[1]
            / "plugins"
            / "plugin_manager"
            / "gui"
            / "qt_compat.py"
        )
        real_import = builtins.__import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            for prefix in blocked_prefixes:
                if name == prefix or name.startswith(prefix + "."):
                    raise ImportError(f"Blocked module {name}")
            if name in available_modules:
                return available_modules[name]
            return real_import(name, globals, locals, fromlist, level)

        spec = importlib.util.spec_from_file_location("_test_qt_compat_isolated", module_path)
        mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, available_modules), patch.object(
            builtins, "__import__", side_effect=fake_import
        ):
            spec.loader.exec_module(mod)
        return mod

    def test_prefers_pyside2_when_available(self):
        pyside2 = types.ModuleType("PySide2")
        qt_core = types.ModuleType("PySide2.QtCore")
        qt_gui = types.ModuleType("PySide2.QtGui")
        qt_widgets = types.ModuleType("PySide2.QtWidgets")
        qt_core.Signal = object()
        pyside2.QtCore = qt_core
        pyside2.QtGui = qt_gui
        pyside2.QtWidgets = qt_widgets

        mod = self._load_qt_compat_isolated(
            {
                "PySide2": pyside2,
                "PySide2.QtCore": qt_core,
                "PySide2.QtGui": qt_gui,
                "PySide2.QtWidgets": qt_widgets,
            },
            blocked_prefixes=("PyQt5", "castervoice"),
        )
        self.assertEqual(mod.QT_BINDING, "PySide2")
        self.assertIs(mod.QtWidgets, qt_widgets)
        self.assertIs(mod.Signal, qt_core.Signal)

    def test_falls_back_to_pyqt5_and_aliases_signal(self):
        pyqt5 = types.ModuleType("PyQt5")
        qt_core = types.ModuleType("PyQt5.QtCore")
        qt_gui = types.ModuleType("PyQt5.QtGui")
        qt_widgets = types.ModuleType("PyQt5.QtWidgets")
        qt_core.pyqtSignal = object()
        pyqt5.QtCore = qt_core
        pyqt5.QtGui = qt_gui
        pyqt5.QtWidgets = qt_widgets

        mod = self._load_qt_compat_isolated(
            {
                "PyQt5": pyqt5,
                "PyQt5.QtCore": qt_core,
                "PyQt5.QtGui": qt_gui,
                "PyQt5.QtWidgets": qt_widgets,
            },
            blocked_prefixes=("PySide2", "castervoice"),
        )
        self.assertEqual(mod.QT_BINDING, "PyQt5")
        self.assertIs(mod.QtCore, qt_core)
        self.assertIs(mod.Signal, qt_core.pyqtSignal)

    def test_falls_back_to_castervoice_qt(self):
        caster_pkg = types.ModuleType("castervoice")
        lib_pkg = types.ModuleType("castervoice.lib")
        qt_mod = types.ModuleType("castervoice.lib.qt")
        qt_core = types.SimpleNamespace(pyqtSignal=object())
        qt_gui = types.SimpleNamespace()
        qt_widgets = types.SimpleNamespace()
        qt_mod.QtCore = qt_core
        qt_mod.QtGui = qt_gui
        qt_mod.QtWidgets = qt_widgets
        caster_pkg.lib = lib_pkg
        lib_pkg.qt = qt_mod

        mod = self._load_qt_compat_isolated(
            {
                "castervoice": caster_pkg,
                "castervoice.lib": lib_pkg,
                "castervoice.lib.qt": qt_mod,
            },
            blocked_prefixes=("PySide2", "PyQt5"),
        )
        self.assertEqual(mod.QT_BINDING, "castervoice.lib.qt")
        self.assertIs(mod.QtGui, qt_gui)
        self.assertIs(mod.Signal, qt_core.pyqtSignal)


class TestUnregisterPrinterHandler(unittest.TestCase):
    """Verifies shared printer handler teardown across Caster API variants."""

    def test_returns_false_for_none_handler(self):
        self.assertFalse(unregister_printer_handler(None))

    def test_uses_unregister_handler_when_supported(self):
        handler = object()
        mock_dh = MagicMock()
        mock_printer = types.SimpleNamespace(get_delegating_handler=lambda: mock_dh)
        caster_pkg = types.ModuleType("castervoice")
        lib_pkg = types.ModuleType("castervoice.lib")
        lib_pkg.printer = mock_printer
        caster_pkg.lib = lib_pkg

        with patch.dict(
            sys.modules,
            {
                "castervoice": caster_pkg,
                "castervoice.lib": lib_pkg,
                "castervoice.lib.printer": mock_printer,
            },
        ):
            result = unregister_printer_handler(handler)

        self.assertTrue(result)
        mock_dh.unregister_handler.assert_called_once_with(handler)

    def test_falls_back_to_internal_handlers_list(self):
        handler = object()
        other = object()

        class LegacyDelegatingHandler:
            def __init__(self):
                self._handlers = [other, handler]

        legacy_dh = LegacyDelegatingHandler()
        mock_printer = types.SimpleNamespace(get_delegating_handler=lambda: legacy_dh)
        caster_pkg = types.ModuleType("castervoice")
        lib_pkg = types.ModuleType("castervoice.lib")
        lib_pkg.printer = mock_printer
        caster_pkg.lib = lib_pkg

        with patch.dict(
            sys.modules,
            {
                "castervoice": caster_pkg,
                "castervoice.lib": lib_pkg,
                "castervoice.lib.printer": mock_printer,
            },
        ):
            result = unregister_printer_handler(handler)

        self.assertTrue(result)
        self.assertEqual(legacy_dh._handlers, [other])

    def test_handles_missing_castervoice_gracefully(self):
        real_import = builtins.__import__

        def block_caster(name, *args, **kwargs):
            if name == "castervoice" or name.startswith("castervoice."):
                raise ImportError("castervoice unavailable")
            return real_import(name, *args, **kwargs)

        with patch.dict(sys.modules, {"castervoice": None, "castervoice.lib": None, "castervoice.lib.printer": None}):
            with patch.object(builtins, "__import__", side_effect=block_caster):
                self.assertFalse(unregister_printer_handler(object()))


class TestDeduplicatedConstantsAndContracts(unittest.TestCase):
    """Verifies shared process lists, shell exclusions, zone canonicalization, and PluginBase."""

    def test_process_lists_and_shell_exclusions_share_canonical_objects(self):
        from plugins.adce import client as adce_client
        from plugins.common import context_resolver, desktop_context
        from plugins.dynamic_cursor import context_mapper

        self.assertIs(adce_client.IDE_PROCESS_NAMES, desktop_context.IDE_PROCESS_NAMES)
        self.assertIs(context_mapper.IDE_PROCESS_NAMES, desktop_context.IDE_PROCESS_NAMES)
        self.assertIs(context_mapper.BROWSER_PROCESS_NAMES, desktop_context.BROWSER_PROCESS_NAMES)
        self.assertIs(context_mapper.TERMINAL_PROCESS_NAMES, desktop_context.TERMINAL_PROCESS_NAMES)
        self.assertIs(context_mapper.WRITING_PROCESS_NAMES, desktop_context.WRITING_PROCESS_NAMES)
        self.assertIs(context_resolver.SHELL_EXCLUDED_CLASSES, desktop_context.SHELL_EXCLUDED_CLASSES)
        self.assertIs(common_pkg.SHELL_EXCLUDED_CLASSES, desktop_context.SHELL_EXCLUDED_CLASSES)

    def test_adce_client_delegates_zone_canonicalization_without_duplicate_table(self):
        from plugins.adce.client import AdceBridgeClient
        from plugins.common.desktop_context import SemanticZone

        self.assertFalse(hasattr(AdceBridgeClient, "_ZONE_SYNONYMS"))

        client = AdceBridgeClient()
        client._current_process = "code"

        client._current_zone = "IntegratedTerminal"
        self.assertEqual(client._canonicalize_zone("IntegratedTerminal"), SemanticZone.TERMINAL)
        self.assertTrue(client.is_ide_terminal())
        self.assertTrue(client.is_zone("2"))

        client._current_zone = "EditorCodeBuffer"
        self.assertEqual(client._canonicalize_zone("EditorCodeBuffer"), SemanticZone.EDITOR)
        self.assertTrue(client.is_ide_editor())
        self.assertTrue(client.is_zone("1"))

        client._current_zone = "GitCommitBox"
        self.assertTrue(client.is_ide_git_commit())

        client._current_zone = "Document"
        self.assertFalse(client.is_ide_git_commit())

        client._current_zone = "Custom_Panel"
        self.assertTrue(client.is_zone("custompanel"))

    def test_all_plugins_share_consistent_plugin_base(self):
        from plugins.adce.plugin import AdcePlugin
        from plugins.dynamic_cursor.plugin import DynamicCursorPlugin
        from plugins.plugin_manager.plugin import PluginManagerPlugin
        from plugins.taskbar_hud.plugin import TaskbarHudPlugin

        self.assertIs(DynamicCursorPlugin.__bases__[0], AdcePlugin.__bases__[0])
        self.assertIs(DynamicCursorPlugin.__bases__[0], TaskbarHudPlugin.__bases__[0])
        self.assertIs(DynamicCursorPlugin.__bases__[0], PluginManagerPlugin.__bases__[0])


if __name__ == "__main__":
    unittest.main()
