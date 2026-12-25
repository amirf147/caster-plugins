# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Integration and regression tests for Caster runtime plugin loading.

Verifies that plugins loaded as bare top-level packages (matching Caster's
PluginManager sys.path layout) share one canonical DesktopContextProvider and
bridge/ADCE singleton instance with zero silent None fallbacks, and deliver
end-to-end ADCE telemetry to TaskbarHudPlugin and DynamicCursorPlugin.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

from plugins.adce.client import AdceBridgeClient
from plugins.adce.plugin import AdcePlugin

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_SRC = REPO_ROOT / "plugins"


def _copy_plugins_tree(dest_plugins_dir: Path) -> None:
    dest_plugins_dir.mkdir(parents=True, exist_ok=True)
    (dest_plugins_dir / "__init__.py").write_text("", encoding="utf-8")
    for name in ("common", "adce", "taskbar_hud", "dynamic_cursor", "plugin_manager"):
        shutil.copytree(
            PLUGINS_SRC / name,
            dest_plugins_dir / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )


def _run_isolated_python(code: str, extra_paths: list[str]) -> dict:
    """Runs code in a fresh Python interpreter with repo root stripped from sys.path."""
    prelude = textwrap.dedent(
        """\
        import json, os, sys
        repo_root = os.path.realpath({repo_root!r})
        sys.path = [p for p in sys.path if os.path.realpath(p or os.getcwd()) != repo_root]
        for p in reversed({extra_paths!r}):
            sys.path.insert(0, p)
        """
    ).format(repo_root=str(REPO_ROOT), extra_paths=extra_paths)

    proc = subprocess.run(
        [sys.executable, "-I", "-c", prelude + "\n" + code],
        cwd=tempfile.gettempdir(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "Isolated runtime check failed (exit {}):\nSTDOUT:\n{}\nSTDERR:\n{}".format(
                proc.returncode, proc.stdout, proc.stderr
            )
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


class TestCasterRuntimeBarePackageLoading(unittest.TestCase):
    """Simulates Caster's real PluginManager bare-package import environment."""

    def setUp(self):
        self._temp_dir = Path(tempfile.mkdtemp(prefix="caster_runtime_loading_"))

    def tearDown(self):
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def test_bare_caster_layout_shares_canonical_singletons_and_delivers_adce_updates(self):
        user_root = self._temp_dir / "user_dir"
        cuc_dir = user_root / "caster_user_content"
        plugins_dir = cuc_dir / "plugins"
        cuc_dir.mkdir(parents=True, exist_ok=True)
        (cuc_dir / "__init__.py").write_text("", encoding="utf-8")
        _copy_plugins_tree(plugins_dir)

        script = textwrap.dedent(
            """\
            import importlib
            import sys
            import types
            from unittest.mock import MagicMock

            # Provide minimal castervoice stubs so test does not depend on installed Caster branch
            cv = types.ModuleType("castervoice")
            cv_lib = types.ModuleType("castervoice.lib")
            cv_printer = types.ModuleType("castervoice.lib.printer")
            cv_printer.BaseMessageHandler = object
            cv_printer.out = lambda *a, **k: None
            cv_printer.get_delegating_handler = lambda: MagicMock()
            cv_plugin = types.ModuleType("castervoice.lib.plugin")

            class _StubPluginBase(object):
                def __init__(self):
                    self._nexus = None
                    self._config = {}
                def initialize(self, nexus, config):
                    self._nexus = nexus
                    self._config = config or {}
                def start(self):
                    pass
                def stop(self):
                    pass

            cv_plugin.PluginBase = _StubPluginBase
            cv_lib.printer = cv_printer
            cv_lib.plugin = cv_plugin
            cv.lib = cv_lib
            sys.modules["castervoice"] = cv
            sys.modules["castervoice.lib"] = cv_lib
            sys.modules["castervoice.lib.printer"] = cv_printer
            sys.modules["castervoice.lib.plugin"] = cv_plugin

            # Mirror Caster PluginManager: bare top-level package imports
            adce_pkg = importlib.import_module("adce")
            taskbar_pkg = importlib.import_module("taskbar_hud")
            cursor_pkg = importlib.import_module("dynamic_cursor")
            pm_pkg = importlib.import_module("plugin_manager")

            import adce.client as ac
            import taskbar_hud.plugin as tp
            import dynamic_cursor.plugin as dp

            assert tp.DesktopContextProvider is not None, "taskbar_hud DesktopContextProvider is None"
            assert dp.DesktopContextProvider is not None, "dynamic_cursor DesktopContextProvider is None"
            assert ac.DesktopContextProvider is tp.DesktopContextProvider
            assert ac.DesktopContextProvider is dp.DesktopContextProvider

            # Cross-import canonicalization: bare common vs qualified caster_user_content.plugins.common
            import common.desktop_context as bare_dc
            import caster_user_content.plugins.common.desktop_context as qual_dc
            assert bare_dc.DesktopContextProvider is qual_dc.DesktopContextProvider
            assert bare_dc.DesktopContextProvider is tp.DesktopContextProvider
            assert bare_dc.SemanticZone is qual_dc.SemanticZone

            # Cross-import canonicalization: bare adce vs qualified caster_user_content.plugins.adce
            import caster_user_content.plugins.adce as qual_adce
            assert adce_pkg.adce is qual_adce.adce
            assert adce_pkg.AdceBridgeClient is qual_adce.AdceBridgeClient

            # Cross-import canonicalization: bridge singletons
            import caster_user_content.plugins.taskbar_hud.bridge as qual_tb
            import caster_user_content.plugins.dynamic_cursor.bridge as qual_dc_bridge
            assert taskbar_pkg.TaskbarHudBridgeClient is qual_tb.TaskbarHudBridgeClient
            assert cursor_pkg.DynamicCursorBridgeClient is qual_dc_bridge.DynamicCursorBridgeClient

            # Verify end-to-end ADCE snapshot delivery to TaskbarHudPlugin and DynamicCursorPlugin
            tp.DesktopContextProvider._reset_for_testing(enable_hooks=False)

            nexus = MagicMock()
            nexus.engine_modes_manager.get_mic_mode.return_value = "on"

            tb_plugin = taskbar_pkg.get_plugin()
            tb_plugin.initialize(nexus, {})
            tb_plugin._bridge.start = MagicMock()
            tb_plugin._bridge.stop = MagicMock()
            tb_plugin.start()

            dc_plugin = cursor_pkg.get_plugin()
            dc_plugin.initialize(nexus, {"autostart_daemon": False})
            dc_plugin._bridge.start = MagicMock()
            dc_plugin._bridge.stop = MagicMock()
            dc_plugin.start()

            adce_pkg.adce._verbose_logging = False
            adce_pkg.adce._ingest_snapshot({
                "focus": {"semantic_zone": "chat_prompt"},
                "window": {"process_name": "Antigravity", "title": "Main Window"},
            })
            chat_zone = tb_plugin._bridge._cached_zone
            chat_badge = dc_plugin._bridge._last_sent_badge_id

            adce_pkg.adce._ingest_snapshot({
                "focus": {"semantic_zone": "address_bar"},
                "window": {"process_name": "Waterfox", "title": "Docs - Waterfox"},
            })
            addr_zone = tb_plugin._bridge._cached_zone
            addr_badge = dc_plugin._bridge._last_sent_badge_id

            adce_pkg.adce._ingest_snapshot({
                "focus": {"semantic_zone": "web_document"},
                "window": {"process_name": "Waterfox", "title": "Docs - Waterfox"},
            })
            web_zone = tb_plugin._bridge._cached_zone
            web_badge = dc_plugin._bridge._last_sent_badge_id

            adce_pkg.adce._ingest_snapshot({
                "focus": {"semantic_zone": "integrated_terminal"},
                "window": {"process_name": "Code", "title": "repo - Code"},
            })
            term_zone = tb_plugin._bridge._cached_zone
            term_badge = dc_plugin._bridge._last_sent_badge_id

            tb_plugin.stop()
            dc_plugin.stop()
            tp.DesktopContextProvider._reset_for_testing(enable_hooks=False)

            print(json.dumps({
                "loaded_pm": pm_pkg.PluginManagerPlugin.name,
                "chat_zone": chat_zone,
                "chat_badge": chat_badge,
                "addr_zone": addr_zone,
                "addr_badge": addr_badge,
                "web_zone": web_zone,
                "web_badge": web_badge,
                "term_zone": term_zone,
                "term_badge": term_badge,
            }))
            """
        )

        # Include site-packages so tomlkit/etc. remain importable under python -I
        site_paths = [p for p in sys.path if "site-packages" in p.lower()]
        result = _run_isolated_python(
            script,
            extra_paths=[str(plugins_dir), str(user_root)] + site_paths,
        )
        self.assertEqual(result["loaded_pm"], "plugin_manager")
        self.assertEqual(result["chat_zone"], "chat_prompt")
        self.assertEqual(result["chat_badge"], "doc_writing")
        self.assertEqual(result["addr_zone"], "address_bar")
        self.assertEqual(result["addr_badge"], "web_globe")
        self.assertEqual(result["web_zone"], "web_document")
        self.assertEqual(result["web_badge"], "web_globe")
        self.assertEqual(result["term_zone"], "integrated_terminal")
        self.assertEqual(result["term_badge"], "terminal_prompt")

    def test_standalone_plugins_directory_without_caster_user_content_package(self):
        standalone_plugins = self._temp_dir / "custom_plugins"
        _copy_plugins_tree(standalone_plugins)

        script = textwrap.dedent(
            """\
            import importlib
            import sys
            import types
            from unittest.mock import MagicMock

            cv = types.ModuleType("castervoice")
            cv_lib = types.ModuleType("castervoice.lib")
            cv_printer = types.ModuleType("castervoice.lib.printer")
            cv_printer.BaseMessageHandler = object
            cv_printer.out = lambda *a, **k: None
            cv_printer.get_delegating_handler = lambda: MagicMock()
            cv_lib.printer = cv_printer
            cv.lib = cv_lib
            sys.modules["castervoice"] = cv
            sys.modules["castervoice.lib"] = cv_lib
            sys.modules["castervoice.lib.printer"] = cv_printer

            # Even without castervoice.lib.plugin or caster_user_content, all plugins load via common.*
            adce_pkg = importlib.import_module("adce")
            taskbar_pkg = importlib.import_module("taskbar_hud")
            cursor_pkg = importlib.import_module("dynamic_cursor")
            pm_pkg = importlib.import_module("plugin_manager")

            import adce.client as ac
            import taskbar_hud.plugin as tp
            import dynamic_cursor.plugin as dp

            assert ac.DesktopContextProvider is tp.DesktopContextProvider
            assert ac.DesktopContextProvider is dp.DesktopContextProvider
            print(json.dumps({"ok": True, "plugins": [
                adce_pkg.AdcePlugin.name,
                taskbar_pkg.TaskbarHudPlugin.name,
                cursor_pkg.DynamicCursorPlugin.name,
                pm_pkg.PluginManagerPlugin.name,
            ]}))
            """
        )

        site_paths = [p for p in sys.path if "site-packages" in p.lower()]
        result = _run_isolated_python(
            script,
            extra_paths=[str(standalone_plugins)] + site_paths,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["plugins"],
            ["adce", "taskbar_hud", "dynamic_cursor", "plugin_manager"],
        )


class TestAdceClientHardening(unittest.TestCase):
    """Tests ADCE host/port configuration updates and fast stale-session reconnect."""

    def test_plugin_initialize_updates_singleton_host_and_port(self):
        client = AdceBridgeClient.get_instance()
        orig_host, orig_port = client._host, client._port
        try:
            plugin = AdcePlugin()
            plugin.initialize(None, {"host": "127.0.0.2", "port": 9424, "autostart": False})
            self.assertIs(plugin._client, client)
            self.assertEqual(client._host, "127.0.0.2")
            self.assertEqual(client._port, 9424)
        finally:
            client.configure(host=orig_host, port=orig_port)

    def test_consecutive_post_404_errors_force_sse_session_reset(self):
        client = AdceBridgeClient(host="127.0.0.1", port=8424)
        client._post_url = "http://127.0.0.1:8424/messages?session_id=stale"
        mock_conn = MagicMock()
        client._active_conn = mock_conn
        client._max_consecutive_post_errors = 3

        err_404 = urllib.error.HTTPError(
            client._post_url, 404, "Not Found", hdrs=None, fp=None
        )
        with patch("urllib.request.urlopen", side_effect=err_404):
            client._query_desktop_context()
            client._query_desktop_context()
            self.assertIsNotNone(client._post_url)
            mock_conn.close.assert_not_called()

            client._query_desktop_context()
            self.assertIsNone(client._post_url)
            mock_conn.close.assert_called_once()
            self.assertEqual(client._consecutive_post_errors, 0)

    def test_successful_post_resets_consecutive_error_counter(self):
        client = AdceBridgeClient(host="127.0.0.1", port=8424)
        client._post_url = "http://127.0.0.1:8424/messages?session_id=live"
        client._consecutive_post_errors = 4

        mock_resp = MagicMock()
        mock_resp.read.return_value = b"{}"
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        with patch("urllib.request.urlopen", return_value=mock_resp):
            client._query_desktop_context()
            self.assertEqual(client._consecutive_post_errors, 0)


if __name__ == "__main__":
    unittest.main()
